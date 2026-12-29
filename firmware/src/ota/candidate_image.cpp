// Candidate image checks D3-D6. See candidate_image.h.
#include "ota/candidate_image.h"

#include <cstring>

namespace OtaImage {

namespace {

// fwimage.py constants (pinned soc/esp32 memory map, bootloader ELF symbols).
const uint8_t kMagic = 0xE9;
const uint8_t kChecksumMagic = 0xEF;
const uint8_t kMaxSegments = 16;
const uint32_t kSixteenMb = 0x1000000u;
const uint32_t kMmuPage = 0x10000u;
const uint32_t kAppDescMagic = 0xABCD5432u;
const uint32_t kAppDescSize = 256;
const uint32_t kNonLoadedLimit = 0x10000000u;
const uint32_t kDromLow = 0x3F400000u, kDromHigh = 0x3F800000u;
const uint32_t kIromLow = 0x400D0000u, kIromHigh = 0x40400000u;
const uint32_t kDramLow = 0x3FFAE000u, kDramHigh = 0x40000000u;
const uint32_t kIramLow = 0x40080000u, kIramHigh = 0x400A0000u;
const uint32_t kRtcIramLow = 0x400C0000u, kRtcIramHigh = 0x400C2000u;
const uint32_t kRtcDramLow = 0x3FF80000u, kRtcDramHigh = 0x3FF82000u;
const uint32_t kRtcDataLow = 0x50000000u, kRtcDataHigh = 0x50002000u;
const uint32_t kDiramIramLow = 0x400A0000u, kDiramIramHigh = 0x400C0000u;
const uint32_t kDiramDramLow = 0x3FFE0000u, kDiramDramHigh = 0x40000000u;
const uint32_t kBootDramLow = 0x3FFF0000u, kBootDramHigh = 0x3FFF04D0u;
const uint32_t kLoaderTextLow = 0x40078000u, kLoaderTextHigh = 0x4007B3AFu;

// "NGFWID2|", masked: an image built from this source must hold exactly one
// marker (build_identity.cpp's record, D5), so neither this parser's rodata
// nor a constant the compiler folds may contain the 8 contiguous bytes (an
// unmasked or merely split table was folded into a literal pool on Xtensa).
// Each byte is XOR 0xA5 and read through volatile, so it is never folded.
const uint8_t kMask = 0xA5;
const volatile uint8_t kMarkerX[] = {'N' ^ kMask, 'G' ^ kMask, 'F' ^ kMask, 'W' ^ kMask,
                                     'I' ^ kMask, 'D' ^ kMask, '2' ^ kMask, '|' ^ kMask};
const uint8_t kMarkerLen = 8;

char markerAt(uint8_t i) { return static_cast<char>(kMarkerX[i] ^ kMask); }

uint32_t le32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
         static_cast<uint32_t>(p[3]) << 24;
}

bool in(uint32_t a, uint32_t lo, uint32_t hi) { return lo <= a && a < hi; }

// bootloader_util_regions_overlap(): half-open intervals, 64-bit so that an
// end at 2^32 cannot wrap.
bool overlap(uint64_t as, uint64_t ae, uint64_t bs, uint64_t be) { return ae > bs && be > as; }

bool shouldMap(uint32_t a) { return in(a, kIromLow, kIromHigh) || in(a, kDromLow, kDromHigh); }

uint32_t dramToIram(uint32_t a) { return kDiramIramLow + (kDiramDramHigh - a) - 4; }
uint32_t iramToDram(uint32_t a) { return kDiramDramLow + (kDiramIramHigh - a) - 4; }

// fwimage.load_address_problem(): verify_load_addresses() of the pinned
// bootloader, minus the run-time stack test. True: [start, end) is loadable.
bool loadable(uint64_t start, uint64_t end, bool noRecurse) {
  if (end == start) return true;
  if (end > 0x100000000ull) return false;
  const uint32_t s = static_cast<uint32_t>(start), last = static_cast<uint32_t>(end - 1);
  if (in(s, kDramLow, kDramHigh) && in(last, kDramLow, kDramHigh)) {
    if (overlap(kBootDramLow, kBootDramHigh, start, end)) return false;  // overlaps bootloader data
    if (!noRecurse && overlap(kDiramDramLow, kDiramDramHigh, start, end)) {
      const uint32_t lo = dramToIram(in(s, kDiramDramLow, kDiramDramHigh) ? s : kDiramDramLow);
      const uint32_t hi =
          dramToIram(in(last, kDiramDramLow, kDiramDramHigh) ? static_cast<uint32_t>(end) : kDiramDramHigh);
      return loadable(lo < hi ? lo : hi, lo < hi ? hi : lo, true);
    }
    return true;
  }
  if (in(s, kIramLow, kIramHigh) && in(last, kIramLow, kIramHigh)) {
    if (overlap(kLoaderTextLow, kLoaderTextHigh, start, end)) return false;  // overlaps loader IRAM
    if (!noRecurse && overlap(kDiramIramLow, kDiramIramHigh, start, end)) {
      const uint32_t lo = iramToDram(in(s, kDiramIramLow, kDiramIramHigh) ? s : kDiramIramLow);
      const uint32_t hi =
          iramToDram(in(last, kDiramIramLow, kDiramIramHigh) ? static_cast<uint32_t>(end) : kDiramIramHigh);
      return loadable(lo < hi ? lo : hi, lo < hi ? hi : lo, true);
    }
    return true;
  }
  return (in(s, kRtcIramLow, kRtcIramHigh) && in(last, kRtcIramLow, kRtcIramHigh)) ||
         (in(s, kRtcDramLow, kRtcDramHigh) && in(last, kRtcDramLow, kRtcDramHigh)) ||
         (in(s, kRtcDataLow, kRtcDataHigh) && in(last, kRtcDataLow, kRtcDataHigh));
}

// §4.2.3 patterns.
bool alnum(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
bool labelRest(char c) { return alnum(c) || c == '.' || c == '_' || c == '+' || c == '-'; }

// A label of 1..max characters up to the next '|', copied into out.
bool label(const char*& p, size_t max, char* out) {
  size_t n = 0;
  if (!alnum(*p)) return false;
  while (*p != '|' && *p != '\0') {
    if (n >= max || !labelRest(*p)) return false;
    out[n++] = *p++;
  }
  out[n] = '\0';
  return *p++ == '|';
}

bool literal(const char*& p, const char* s) {
  const size_t n = std::strlen(s);
  if (std::strncmp(p, s, n) != 0) return false;
  p += n;
  return true;
}

bool target(const char*& p, char* out) {
  size_t n = 0;
  while (*p != '|' && *p != '\0') {
    const char c = *p;
    if (n >= 16 || !((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) return false;
    out[n++] = *p++;
  }
  out[n] = '\0';
  return n >= 1 && *p++ == '|';
}

// 1..4 distinct ascending `ver` values (1..255, no leading zero), comma
// separated, then '|'.
bool verSet(const char*& p, uint8_t* mask, bool* high) {
  *mask = 0;
  int count = 0, last = 0;
  for (;;) {
    if (*p < '1' || *p > '9') return false;  // no leading zero, no empty value
    int v = 0, digits = 0;
    while (*p >= '0' && *p <= '9') {
      v = v * 10 + (*p++ - '0');
      if (++digits > 3) return false;
    }
    if (v > 255 || v <= last || ++count > 4) return false;
    last = v;
    if (v <= 7) *mask = static_cast<uint8_t>(*mask | 1u << v);
    else *high = true;
    if (*p == '|') {
      ++p;
      return true;
    }
    if (*p++ != ',') return false;
  }
}

}  // namespace

void CandidateCheck::reset(uint32_t size) {
  size_ = size;
  fed_ = 0;
  all_ = OtaProtocol::Sha256();
  image_ = OtaProtocol::Sha256();
  st_ = St::Header;
  verdict_ = Policy::Ok;
  std::memset(hdr_, 0, sizeof hdr_);
  std::memset(seg_, 0, sizeof seg_);
  std::memset(digest_, 0, sizeof digest_);
  std::memset(computed_, 0, sizeof computed_);
  pos_ = 0;
  need_ = sizeof hdr_;
  count_ = 0;
  index_ = 0;
  checksum_ = kChecksumMagic;
  seg_off_ = 0;
  seg_len_ = 0;
  end_ = 0;
  std::memset(desc_, 0, sizeof desc_);
  match_ = 0;
  markers_ = 0;
  capturing_ = false;
  rec_len_ = 0;
  std::memset(rec_, 0, sizeof rec_);
}

void CandidateCheck::fail(Policy p) {
  if (verdict_ == Policy::Ok) verdict_ = p;
  st_ = St::Failed;
}

void CandidateCheck::scan(uint8_t b) {
  if (capturing_) {
    if (rec_len_ < kFwid2Max) rec_[rec_len_++] = static_cast<char>(b);
    if (b == 0 || rec_len_ == kFwid2Max) capturing_ = false;
  }
  if (b == static_cast<uint8_t>(markerAt(match_))) {
    if (++match_ < kMarkerLen) return;
    match_ = 0;
    if (markers_ < 255) ++markers_;
    if (markers_ == 1) {
      for (uint8_t i = 0; i < kMarkerLen; ++i) rec_[i] = markerAt(i);
      rec_len_ = kMarkerLen;
      capturing_ = true;
    }
    return;
  }
  match_ = b == static_cast<uint8_t>(markerAt(0)) ? 1 : 0;
}

void CandidateCheck::segmentHeader() {
  const uint32_t addr = le32(seg_), len = le32(seg_ + 4);
  seg_off_ = pos_;  // offset of the segment's first data byte
  seg_len_ = len;
  if (len % 4 != 0 || len >= kSixteenMb) return fail(Policy::SegmentLength);
  const bool mapped = shouldMap(addr);
  // App partitions start on a 64 KiB boundary, so the flash address and the
  // image offset agree modulo the page.
  if (mapped && seg_off_ % kMmuPage != addr % kMmuPage) return fail(Policy::MmuAlignment);
  if (!mapped && addr < kNonLoadedLimit) return fail(Policy::NonLoaded);
  if (!mapped && !loadable(addr, static_cast<uint64_t>(addr) + len, false)) return fail(Policy::LoadAddress);
  if (index_ == 0) {
    if (!in(addr, kDromLow, kDromHigh)) return fail(Policy::NotDrom);
    if (len < kAppDescSize) return fail(Policy::NoAppDesc);
  }
  st_ = St::SegData;
  need_ = len;
}

void CandidateCheck::byte(uint8_t b) {
  switch (st_) {
    case St::Header:
      hdr_[sizeof hdr_ - need_] = b;
      if (--need_ > 0) return;
      // esp_image_header_t: magic, segment_count, ..., chip_id at 12,
      // hash_appended at 23.
      if (hdr_[0] != kMagic) return fail(Policy::Magic);
      if ((hdr_[12] | hdr_[13] << 8) != 0x0000) return fail(Policy::Chip);
      count_ = hdr_[1];
      if (count_ == 0 || count_ > kMaxSegments) return fail(Policy::Segments);
      if (hdr_[23] != 1) return fail(Policy::NoHash);
      st_ = St::SegHeader;
      need_ = sizeof seg_;
      return;
    case St::SegHeader:
      seg_[sizeof seg_ - need_] = b;
      if (--need_ > 0) return;
      ++pos_;  // the data starts after this byte
      segmentHeader();
      --pos_;  // byte() advances pos_ itself
      if (st_ != St::SegData || need_ > 0) return;
      break;  // an empty segment ends here
    case St::SegData: {
      checksum_ ^= b;
      const uint32_t k = pos_ - seg_off_;
      if (index_ == 0 && k < 4) desc_[k] = b;
      if (--need_ > 0) return;
      break;
    }
    case St::Pad:
      if (--need_ > 0) return;
      // process_checksum(): the checksum is the last byte of the padded block.
      if (b != checksum_) return fail(Policy::Checksum);
      st_ = St::Digest;
      need_ = sizeof digest_;
      return;
    case St::Digest:
      digest_[sizeof digest_ - need_] = b;
      if (--need_ > 0) return;
      if (std::memcmp(digest_, computed_, sizeof digest_) != 0) return fail(Policy::Digest);
      st_ = St::Tail;
      return;
    case St::Tail: return fail(Policy::Trailing);
    case St::Failed: return;
  }
  // The end of segment index_ (SegData, or an empty one in SegHeader).
  if (index_ == 0 && le32(desc_) != kAppDescMagic) return fail(Policy::NoAppDesc);
  if (++index_ < count_) {
    st_ = St::SegHeader;
    need_ = sizeof seg_;
    return;
  }
  const uint32_t next = pos_ + 1;  // offset after the last segment byte
  end_ = (next + 1 + 15) & ~15u;
  if (end_ < next) return fail(Policy::Truncated);
  st_ = St::Pad;
  need_ = end_ - next;
}

void CandidateCheck::feed(const uint8_t* p, size_t n) {
  if (n > size_ - fed_) n = size_ - fed_;
  if (n == 0) return;
  all_.update(p, n);
  size_t imgFrom = 0;
  bool imgOpen = st_ != St::Digest && st_ != St::Tail;  // [0, end) still being fed
  for (size_t i = 0; i < n; ++i) {
    scan(p[i]);
    const St before = st_;
    byte(p[i]);
    ++pos_;
    if (imgOpen && before == St::Pad && st_ == St::Digest) {
      // The checksum byte was the last byte of [0, end): close the image hash.
      image_.update(p + imgFrom, i + 1 - imgFrom);
      OtaProtocol::Sha256 h = image_;
      h.finish(computed_);
      imgOpen = false;
    }
    if (st_ == St::Failed) imgOpen = false;
  }
  if (imgOpen) image_.update(p + imgFrom, n - imgFrom);
  fed_ += static_cast<uint32_t>(n);
}

void CandidateCheck::readback(uint8_t out[32]) const {
  OtaProtocol::Sha256 h = all_;
  h.finish(out);
}

Policy CandidateCheck::policy() const {
  if (verdict_ != Policy::Ok) return verdict_;
  if (!complete() || st_ != St::Tail) return Policy::Truncated;
  return Policy::Ok;
}

bool CandidateCheck::identity(Fwid2* out) const {
  std::memset(out, 0, sizeof *out);
  if (markers_ != 1 || rec_len_ < kMarkerLen + 1 || rec_[rec_len_ - 1] != '\0') return false;
  const char* p = rec_ + kMarkerLen;
  bool ok = label(p, 32, out->version) && label(p, 40, out->build_hash) && literal(p, "target=") &&
            target(p, out->target) && literal(p, "session=") && verSet(p, &out->session, &out->high) &&
            literal(p, "ota=") && verSet(p, &out->ota, &out->high) && literal(p, "jr=") &&
            verSet(p, &out->jr, &out->high) && literal(p, "jw=") && verSet(p, &out->jw, &out->high) &&
            literal(p, "dv=") && (*p == '0' || *p == '1');
  if (ok) {
    out->dv = static_cast<uint8_t>(*p++ - '0');
    ok = *p++ == '|' && *p == '\0' && static_cast<size_t>(p - rec_) == rec_len_ - 1;
  }
  if (!ok) std::memset(out, 0, sizeof *out);
  return ok;
}

bool compatibleV1(const Fwid2& f) {
  const uint8_t v1 = 1u << 1;
  return (f.session & v1) && (f.ota & v1) && (f.jr & v1) && (f.jw & v1) && f.dv == 1;
}

const char* policyName(Policy p) {
  switch (p) {
    case Policy::Ok: return "ok";
    case Policy::Magic: return "magic";
    case Policy::Chip: return "chip";
    case Policy::Segments: return "segments";
    case Policy::NoHash: return "no_hash";
    case Policy::SegmentLength: return "segment_length";
    case Policy::MmuAlignment: return "mmu_alignment";
    case Policy::NonLoaded: return "non_loaded";
    case Policy::LoadAddress: return "load_address";
    case Policy::NotDrom: return "not_drom";
    case Policy::NoAppDesc: return "no_app_desc";
    case Policy::Checksum: return "checksum";
    case Policy::Digest: return "digest";
    case Policy::Truncated: return "truncated";
    case Policy::Trailing: return "trailing";
  }
  return "?";
}

}  // namespace OtaImage
