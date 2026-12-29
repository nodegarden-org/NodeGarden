// SHA-256 (FIPS 180-4), portable C++11 with no allocation.
//
// The OTA protocol needs SHA-256 for the operation fingerprint and the durable
// event digests (docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.3). This
// implementation has no platform dependency, so the host tests run exactly the
// code the firmware ships; it is checked against the FIPS 180-2 examples in
// test/vectors/ota_protocol_v1.txt. It is not used for image hashing.
#pragma once

#include <cstddef>
#include <cstdint>

namespace OtaProtocol {

class Sha256 {
 public:
  Sha256();
  void update(const void* data, size_t len);
  // Finalises; the object must not be updated afterwards.
  void finish(uint8_t out[32]);
  // Lowercase hex digest, NUL-terminated (65 bytes).
  void finishHex(char out[65]);

 private:
  void block(const uint8_t* p);
  uint32_t h_[8];
  uint8_t buf_[64];
  uint64_t bytes_;
  size_t used_;
};

// Lowercase hex SHA-256 of [data, data + len), NUL-terminated.
void sha256Hex(const void* data, size_t len, char out[65]);

}  // namespace OtaProtocol
