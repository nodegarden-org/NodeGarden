// Host test: the running-image identity H(R) (src/ota/image_identity.cpp,
// §10.3). Synthetic ESP32 images built here by the rules of
// firmware/scripts/fwimage.py inspect_app_image (header, segments, checksum
// at the padded end, appended SHA-256), each adversarial change refused by
// name; then, when given, the shipped release image measured inside a
// partition-sized, 0xFF-padded slot and compared with the values
// fwimage.py and hashlib computed (the runner passes them):
//
//   test_image_identity [<firmware.bin> <expected_L> <expected_sha256>]
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_image_identity.cpp
//       src/ota/image_identity.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

#include "ota/image_identity.h"
#include "ota/sha256.h"

using OtaImage::Result;

static int failures = 0, checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

struct Slot : OtaImage::FlashReader {
  Bytes b;
  int fail_at = -1;  // fail the read covering this offset
  int reads = 0;
  bool read(uint32_t off, uint8_t* buf, size_t n) override {
    ++reads;
    if (fail_at >= 0 && off <= static_cast<uint32_t>(fail_at) && static_cast<uint32_t>(fail_at) < off + n)
      return false;
    if (off > b.size() || b.size() - off < n) return false;
    std::memcpy(buf, b.data() + off, n);
    return true;
  }
};

static void le32(Bytes& b, size_t at, uint32_t v) {
  for (int i = 0; i < 4; ++i) b[at + i] = static_cast<uint8_t>(v >> (8 * i));
}

// An image with `segs` segments of `len` bytes each (fwimage.py's layout).
static Bytes image(int segs = 2, uint32_t len = 4096, bool fix = true) {
  Bytes b(24, 0);
  b[0] = 0xE9;
  b[1] = static_cast<uint8_t>(segs);
  b[2] = 2;
  b[3] = 0x20;
  le32(b, 4, 0x400D1234u);
  b[23] = 1;  // hash_appended
  uint8_t sum = 0xEF;
  for (int s = 0; s < segs; ++s) {
    const size_t at = b.size();
    b.resize(at + 8 + len);
    le32(b, at, 0x3F400020u + 0x10000u * s);
    le32(b, at + 4, len);
    for (uint32_t i = 0; i < len; ++i) {
      const uint8_t v = static_cast<uint8_t>((i * 7 + s * 13) & 0xFF);
      b[at + 8 + i] = v;
      sum ^= v;
    }
  }
  const size_t end = (b.size() + 1 + 15) & ~static_cast<size_t>(15);
  b.resize(end, 0);
  b[end - 1] = fix ? sum : static_cast<uint8_t>(sum ^ 1);
  uint8_t d[32];
  OtaProtocol::Sha256 h;
  h.update(b.data(), b.size());
  h.finish(d);
  b.insert(b.end(), d, d + 32);
  return b;
}

static Bytes sha(const Bytes& b, size_t n) {
  Bytes d(32);
  OtaProtocol::Sha256 h;
  h.update(b.data(), n);
  h.finish(d.data());
  return d;
}

static OtaImage::Identity run(Slot& s, uint32_t size, size_t chunk = 256) {
  std::vector<uint8_t> buf(chunk);
  return OtaImage::measure(s, size, buf.data(), buf.size());
}

static Slot slotOf(const Bytes& img, uint32_t size = 0x140000) {
  Slot s;
  s.b = img;
  s.b.resize(size, 0xFF);
  return s;
}

static void synthetic() {
  const Bytes img = image();
  Slot s = slotOf(img);
  const OtaImage::Identity id = run(s, 0x140000);
  check(id.result == Result::Ok && id.len == img.size(), "IM-1", "L = header + segments + padding + digest");
  check(Bytes(id.sha256, id.sha256 + 32) == sha(img, img.size()), "IM-1", "H(R) over [0, L)");
  // Chunk sizes do not change the result.
  Slot s2 = slotOf(img);
  const OtaImage::Identity id2 = run(s2, 0x140000, 4093);
  check(id2.result == Result::Ok && std::memcmp(id2.sha256, id.sha256, 32) == 0, "IM-2", "chunking invariant");
  // Trailing partition bytes (0xFF) are not part of the identity.
  Slot s3 = slotOf(img);
  s3.b[img.size()] = 0x00;
  check(run(s3, 0x140000).result == Result::Ok, "IM-3", "bytes after L are outside the identity");

  struct Case {
    const char* id;
    Result want;
    void (*spoil)(Bytes&);
  };
  const Case cases[] = {
      {"IM-4", Result::Magic, [](Bytes& b) { b[0] = 0xE8; }},
      {"IM-5", Result::Chip, [](Bytes& b) { b[12] = 5; }},
      {"IM-6", Result::Segments, [](Bytes& b) { b[1] = 0; }},
      {"IM-7", Result::Segments, [](Bytes& b) { b[1] = 17; }},
      {"IM-8", Result::NoHash, [](Bytes& b) { b[23] = 0; }},
      {"IM-9", Result::SegmentLength, [](Bytes& b) { le32(b, 28, 4095); }},
      {"IM-10", Result::Digest, [](Bytes& b) { b[b.size() - 1] ^= 1; }},
      {"IM-11", Result::Digest, [](Bytes& b) { b[100] ^= 1; b[b.size() - 33] ^= 1; }},  // checksum still ok? see IM-12
  };
  for (const Case& c : cases) {
    Bytes b = image();
    c.spoil(b);
    Slot sl = slotOf(b);
    const OtaImage::Identity r = run(sl, 0x140000);
    check(r.result != Result::Ok && r.len == 0, c.id, "refused");
    if (c.want != Result::Digest) check(r.result == c.want, c.id, OtaImage::resultName(r.result));
  }
  {  // The checksum byte.
    Slot sl = slotOf(image(2, 4096, false));
    check(run(sl, 0x140000).result == Result::Checksum, "IM-12", "checksum mismatch");
  }
  {  // Segment larger than the partition.
    Bytes b = image();
    le32(b, 28, 0x200000u);
    Slot sl = slotOf(b);
    check(run(sl, 0x140000).result == Result::Bounds, "IM-13", "segment past the partition");
  }
  {  // Image truncated at the partition end.
    const Bytes b = image();
    Slot sl;
    sl.b = Bytes(b.begin(), b.end() - 10);
    check(run(sl, static_cast<uint32_t>(sl.b.size())).result == Result::Bounds, "IM-14", "digest past the end");
  }
  {  // A failing flash read.
    Slot sl = slotOf(image());
    sl.fail_at = 3000;
    check(run(sl, 0x140000).result == Result::ReadError, "IM-15", "read error");
  }
  {  // A chunk buffer too small.
    Slot sl = slotOf(image());
    uint8_t tiny[16];
    check(OtaImage::measure(sl, 0x140000, tiny, sizeof tiny).result == Result::Chunk, "IM-16", "chunk refused");
  }
}

static int hexval(char c) { return c <= '9' ? c - '0' : c - 'a' + 10; }

static void release(const char* path, uint32_t want_len, const char* want_sha) {
  std::ifstream f(path, std::ios::binary);
  const Bytes img((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
  check(!img.empty(), "RL-1", std::string("read ") + path);
  Slot s = slotOf(img);
  const OtaImage::Identity id = run(s, 0x140000, 1024);
  Bytes want(32);
  for (int i = 0; i < 32 && std::strlen(want_sha) == 64; ++i)
    want[i] = static_cast<uint8_t>(hexval(want_sha[2 * i]) << 4 | hexval(want_sha[2 * i + 1]));
  check(id.result == Result::Ok, "RL-2", std::string("release image: ") + OtaImage::resultName(id.result));
  check(id.len == want_len, "RL-3", "L equals fwimage.py image_length (" + std::to_string(id.len) + ")");
  check(Bytes(id.sha256, id.sha256 + 32) == want, "RL-4", "H(R) equals the artifact SHA-256");
}

int main(int argc, char** argv) {
  synthetic();
  if (argc == 4) release(argv[1], static_cast<uint32_t>(std::stoul(argv[2])), argv[3]);
  std::printf("image identity: %d checks, %d failed%s\n", checks, failures, argc == 4 ? " (with release image)" : "");
  return failures == 0 ? 0 : 1;
}
