// Running-image identity H(R). See image_identity.h.
#include "ota/image_identity.h"

#include <cstring>

#include "ota/sha256.h"

namespace OtaImage {

namespace {

const uint8_t kMagic = 0xE9;
const uint8_t kChecksumMagic = 0xEF;
const uint32_t kHeaderSize = 24;
const uint32_t kSegmentHeaderSize = 8;
const uint32_t kDigestSize = 32;
const uint8_t kMaxSegments = 16;
const uint32_t kSixteenMb = 0x1000000u;

uint32_t le32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
         static_cast<uint32_t>(p[3]) << 24;
}

Identity fail(Result r) {
  Identity id;
  std::memset(&id, 0, sizeof id);
  id.result = r;
  return id;
}

// Reads [off, off + n) through `chunk`, feeding the hash and the checksum.
bool stream(FlashReader& r, uint32_t off, uint32_t n, uint8_t* chunk, size_t cap, OtaProtocol::Sha256* h,
            uint8_t* checksum) {
  while (n > 0) {
    const uint32_t k = n < cap ? n : static_cast<uint32_t>(cap);
    if (!r.read(off, chunk, k)) return false;
    h->update(chunk, k);
    if (checksum != nullptr)
      for (uint32_t i = 0; i < k; ++i) *checksum ^= chunk[i];
    off += k;
    n -= k;
  }
  return true;
}

}  // namespace

Identity measure(FlashReader& r, uint32_t size, uint8_t* chunk, size_t cap) {
  if (chunk == nullptr || cap < 64) return fail(Result::Chunk);
  if (size < kHeaderSize) return fail(Result::Bounds);
  uint8_t hdr[kHeaderSize];
  if (!r.read(0, hdr, kHeaderSize)) return fail(Result::ReadError);
  // esp_image_header_t: magic, segment_count, spi_mode, spi_size_freq,
  // entry(4), wp_pin, drv[3], chip_id(2) at 12, min_chip_rev, min/max rev
  // full(2+2), reserved[4], hash_appended at 23.
  if (hdr[0] != kMagic) return fail(Result::Magic);
  if ((hdr[12] | hdr[13] << 8) != 0x0000) return fail(Result::Chip);
  const uint8_t segments = hdr[1];
  if (segments == 0 || segments > kMaxSegments) return fail(Result::Segments);
  if (hdr[23] != 1) return fail(Result::NoHash);

  OtaProtocol::Sha256 h;
  h.update(hdr, kHeaderSize);
  uint8_t checksum = kChecksumMagic;
  uint32_t pos = kHeaderSize;
  for (uint8_t i = 0; i < segments; ++i) {
    if (pos > size || size - pos < kSegmentHeaderSize) return fail(Result::Bounds);
    uint8_t seg[kSegmentHeaderSize];
    if (!r.read(pos, seg, kSegmentHeaderSize)) return fail(Result::ReadError);
    h.update(seg, kSegmentHeaderSize);
    const uint32_t len = le32(seg + 4);
    if (len % 4 != 0 || len >= kSixteenMb) return fail(Result::SegmentLength);
    pos += kSegmentHeaderSize;
    if (size - pos < len) return fail(Result::Bounds);
    if (!stream(r, pos, len, chunk, cap, &h, &checksum)) return fail(Result::ReadError);
    pos += len;
  }
  // process_checksum(): one byte, then padding to the 16-byte boundary; the
  // checksum is the last byte of the padded block.
  const uint32_t end = (pos + 1 + 15) & ~15u;
  if (end < pos || end > size) return fail(Result::Bounds);
  if (!stream(r, pos, end - pos - 1, chunk, cap, &h, nullptr)) return fail(Result::ReadError);
  uint8_t stored;
  if (!r.read(end - 1, &stored, 1)) return fail(Result::ReadError);
  h.update(&stored, 1);
  if (stored != checksum) return fail(Result::Checksum);
  if (size - end < kDigestSize) return fail(Result::Bounds);
  uint8_t digest[kDigestSize];
  if (!r.read(end, digest, kDigestSize)) return fail(Result::ReadError);
  OtaProtocol::Sha256 image = h;  // [0, end)
  uint8_t computed[32];
  image.finish(computed);
  if (std::memcmp(computed, digest, kDigestSize) != 0) return fail(Result::Digest);
  h.update(digest, kDigestSize);  // [0, L)
  Identity id;
  id.result = Result::Ok;
  id.len = end + kDigestSize;
  h.finish(id.sha256);
  return id;
}

const char* resultName(Result r) {
  switch (r) {
    case Result::Ok: return "ok";
    case Result::ReadError: return "read_error";
    case Result::Magic: return "magic";
    case Result::Chip: return "chip";
    case Result::Segments: return "segments";
    case Result::NoHash: return "no_hash";
    case Result::SegmentLength: return "segment_length";
    case Result::Bounds: return "bounds";
    case Result::Checksum: return "checksum";
    case Result::Digest: return "digest";
    case Result::Chunk: return "chunk";
  }
  return "?";
}

}  // namespace OtaImage
