// Running-image identity H(R) (§10.3, Durable OTA Admission): the canonical
// length L of the ESP32 application image at the start of a partition and
// the SHA-256 of its bytes [0, L). Pure: the bytes come through a read port;
// nothing here writes flash, marks an image or restarts.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §10.3 ("Running
// identity: SHA-256 of partition bytes [0, L), with L the independently
// parsed canonical length"; "Canonical length L and image policy"), §4.5.4
// step 9 (identity_unavailable), §5.5.3 (baseline: running identity equals
// expect_*), §7.4 C-4 (an identity that is not computed is unavailable, never
// a difference).
//
// What is checked, in firmware/scripts/fwimage.py inspect_app_image order:
// magic 0xE9, chip id ESP32 (0x0000), 1..16 segments, hash_appended = 1;
// per segment: the header within the partition, data length a multiple of 4
// and below 16 MiB, data within the partition; the checksum byte (0xEF xor
// every segment byte) at the 16-byte padded end; the appended SHA-256 over
// [0, end) equal to the stored digest. L = end + 32.
//
// What is NOT checked here: the load-address, MMU-page, DROM-descriptor and
// non-loaded-segment POLICY rules. Those decide whether a CANDIDATE may be
// selected (§10.3 D4, next package: the executor's port of fwimage.py). The
// running image was already accepted by the bootloader; for it, the appended
// digest check proves the measured bytes are exactly the bytes the build
// produced, so a structural parse plus that check fixes L without trusting
// any label. Any failure leaves the identity unavailable (fail closed: no
// admission, no baseline), never a guessed length.
//
// Memory: the caller provides the chunk buffer (keep it off the task stack
// for a large chunk); two SHA-256 contexts (~220 B) are on the stack.
// Time: one sequential pass over L bytes (~1 MB for a NodeGarden build);
// the measured duration on the target is a bench item (§10.3 VERIFY).
#pragma once

#include <cstddef>
#include <cstdint>

namespace OtaImage {

// Partition-relative reads. True iff all n bytes were read.
class FlashReader {
 public:
  virtual bool read(uint32_t offset, uint8_t* buf, size_t n) = 0;

 protected:
  ~FlashReader() {}
};

enum class Result : uint8_t {
  Ok,
  ReadError,      // a read failed
  Magic,          // not 0xE9
  Chip,           // chip id not ESP32
  Segments,       // 0 or more than 16 segments
  NoHash,         // hash_appended != 1
  SegmentLength,  // a segment length not a multiple of 4, or >= 16 MiB
  Bounds,         // a header, segment, checksum or digest past the partition
  Checksum,       // the checksum byte differs
  Digest,         // the appended SHA-256 differs
  Chunk,          // the chunk buffer is smaller than 64 bytes
};

struct Identity {
  Result result;
  uint32_t len;        // L; 0 unless Ok
  uint8_t sha256[32];  // H(R) over [0, L); zero unless Ok
};

Identity measure(FlashReader& r, uint32_t partition_size, uint8_t* chunk, size_t chunk_size);

const char* resultName(Result r);

}  // namespace OtaImage
