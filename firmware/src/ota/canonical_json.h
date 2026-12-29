// Canonical JSON for OTA protocol v1 (docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md
// §4.2.1): a recognizer that accepts exactly the canonical bytes, and a writer
// that produces them. No allocation; parsed values point into the input.
//
// The grammar (identical to hub/nodegarden/ota/protocol.py):
//   * one object; members sorted strictly by key bytes, so no duplicates;
//   * strings of printable ASCII 0x20-0x7E without '"' or '\' (no escapes);
//   * integers "0" or [1-9][0-9]*: no sign, leading zero, fraction or exponent;
//   * true / false; no null;
//   * arrays of integers only;
//   * objects nested at most two deep (arrays do not count);
//   * no whitespace and nothing after the object.
// "Parse, re-serialise canonically, compare" (§4.2.1) and this recognizer
// accept the same inputs.
#pragma once

#include <cstddef>
#include <cstdint>

namespace OtaProtocol {

enum class JType : uint8_t { Object, String, Integer, Bool, Array };

const uint8_t kMaxArray = 4;      // >= every v1 set (seq_set: 3 elements)
const uint16_t kMaxMembers = 64;  // > every v1 whitelist (hello: 42 paths)

struct JMember {
  const char* key;
  uint16_t keyLen;
  int16_t parent;  // index of the enclosing object member; -1 = top level
  JType type;
  // String
  const char* str;
  uint16_t strLen;
  // Integer: exact when it has at most 10 digits; otherwise big (above every
  // v1 domain) and num is 0.
  uint64_t num;
  bool big;
  // Bool
  bool flag;
  // Array: element count (saturating at 255), the first kMaxArray elements,
  // and whether any element exceeds 4294967295.
  uint8_t arrLen;
  uint32_t arr[kMaxArray];
  bool arrBig;
  // Object: number of direct members
  uint8_t children;
};

// Members in document order (an object member precedes its children). A
// message with more than kMaxMembers members keeps only the first ones;
// `total` counts all of them. No v1 message has that many (a whitelist path
// occurs at most once), and protocol_v1 refuses such a message as
// unknown_field before reading it, as protocol.py does (MAX_MEMBERS).
struct JDoc {
  JMember m[kMaxMembers];
  uint16_t count;
  uint16_t total;
};

// True iff [data, data + len) is canonical. Fills `doc` either way.
bool parseCanonical(const char* data, size_t len, JDoc& doc);

// Builds one canonical message from "key" / "object.key" paths in any order.
// Paths and string values must stay valid until write(). A string that a
// canonical message cannot carry, a path with more than one '.', a duplicate
// path, or more than kMaxEntries entries makes write() fail.
class MessageBuilder {
 public:
  static const uint8_t kMaxEntries = 48;

  MessageBuilder();
  void addString(const char* path, const char* value);  // NUL-terminated
  void addString(const char* path, const char* value, size_t len);
  void addUint(const char* path, uint64_t value);
  void addBool(const char* path, bool value);
  void addUintArray(const char* path, const uint32_t* values, uint8_t n);

  // Writes the canonical bytes and returns their length; 0 on any error or
  // if they do not fit in `cap` bytes. Nothing is NUL-terminated.
  size_t write(char* out, size_t cap) const;

 private:
  struct Entry {
    const char* path;
    JType type;
    const char* str;
    size_t strLen;
    uint64_t num;
    bool flag;
    uint32_t arr[kMaxArray];
    uint8_t arrLen;
  };
  Entry* add(const char* path, JType type);
  Entry e_[kMaxEntries];
  uint8_t n_;
  bool bad_;
};

}  // namespace OtaProtocol
