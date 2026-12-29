#include "canonical_json.h"

#include <cstring>

namespace OtaProtocol {

namespace {

struct Scan {
  const char* d;
  size_t n;
  size_t i;
  JDoc* doc;
  JMember spill;  // target for members beyond kMaxMembers

  bool at(size_t k, uint8_t& c) const {
    if (k >= n) return false;
    c = static_cast<uint8_t>(d[k]);
    return true;
  }
};

bool keyLess(const char* a, size_t al, const char* b, size_t bl) {
  int c = std::memcmp(a, b, al < bl ? al : bl);
  return c < 0 || (c == 0 && al < bl);
}

// '"' then printable ASCII except '"' and '\', then '"'.
bool scanString(Scan& s, const char*& str, uint16_t& len) {
  uint8_t c;
  if (!s.at(s.i, c) || c != '"') return false;
  size_t j = s.i + 1;
  for (;;) {
    if (!s.at(j, c)) return false;
    if (c == '"') break;
    if (c < 0x20 || c > 0x7E || c == '\\') return false;
    ++j;
  }
  str = s.d + s.i + 1;
  len = static_cast<uint16_t>(j - s.i - 1);
  s.i = j + 1;
  return true;
}

// "0" or [1-9][0-9]*. More than 10 digits is reported as big.
bool scanInteger(Scan& s, uint64_t& num, bool& big) {
  uint8_t c;
  if (!s.at(s.i, c) || c < '0' || c > '9') return false;
  num = 0;
  big = false;
  if (c == '0') {
    ++s.i;
    return true;  // a following digit is refused by the caller
  }
  size_t digits = 0;
  while (s.at(s.i, c) && c >= '0' && c <= '9') {
    if (++digits > 10) {
      big = true;
    } else {
      num = num * 10 + (c - '0');
    }
    ++s.i;
  }
  if (big) num = 0;
  return true;
}

bool scanArray(Scan& s, JMember& m) {
  ++s.i;  // '['
  uint8_t c;
  if (!s.at(s.i, c)) return false;
  if (c == ']') {
    ++s.i;
    return true;
  }
  for (;;) {
    uint64_t v;
    bool big;
    if (!scanInteger(s, v, big)) return false;
    if (big || v > 0xFFFFFFFFull) m.arrBig = true;
    if (m.arrLen < kMaxArray) m.arr[m.arrLen] = static_cast<uint32_t>(v);
    if (m.arrLen < 255) ++m.arrLen;
    if (!s.at(s.i, c)) return false;
    ++s.i;
    if (c == ']') return true;
    if (c != ',') return false;
  }
}

bool scanObject(Scan& s, int depth, int16_t parent, uint8_t& children) {
  uint8_t c;
  if (!s.at(s.i, c) || c != '{') return false;
  ++s.i;
  children = 0;
  if (!s.at(s.i, c)) return false;
  if (c == '}') {
    ++s.i;
    return true;
  }
  const char* prev = nullptr;
  uint16_t prevLen = 0;
  for (;;) {
    const char* key;
    uint16_t keyLen;
    if (!scanString(s, key, keyLen)) return false;
    if (prev != nullptr && !keyLess(prev, prevLen, key, keyLen)) return false;  // unsorted or duplicate
    prev = key;
    prevLen = keyLen;
    if (!s.at(s.i, c) || c != ':') return false;
    ++s.i;

    int16_t idx = -2;
    JMember* m = &s.spill;
    if (s.doc->count < kMaxMembers) {
      idx = static_cast<int16_t>(s.doc->count++);
      m = &s.doc->m[idx];
    }
    if (s.doc->total < 0xFFFF) ++s.doc->total;
    std::memset(m, 0, sizeof(*m));
    m->key = key;
    m->keyLen = keyLen;
    m->parent = parent;
    if (children < 255) ++children;

    if (!s.at(s.i, c)) return false;
    if (c == '"') {
      m->type = JType::String;
      if (!scanString(s, m->str, m->strLen)) return false;
    } else if (c == '{') {
      if (depth >= 2) return false;
      m->type = JType::Object;
      uint8_t nested = 0;
      if (!scanObject(s, depth + 1, idx, nested)) return false;
      m->children = nested;  // m is still valid: members are only appended
    } else if (c == '[') {
      m->type = JType::Array;
      if (!scanArray(s, *m)) return false;
    } else if (c == 't') {
      if (s.n - s.i < 4 || std::memcmp(s.d + s.i, "true", 4) != 0) return false;
      m->type = JType::Bool;
      m->flag = true;
      s.i += 4;
    } else if (c == 'f') {
      if (s.n - s.i < 5 || std::memcmp(s.d + s.i, "false", 5) != 0) return false;
      m->type = JType::Bool;
      m->flag = false;
      s.i += 5;
    } else {
      m->type = JType::Integer;
      if (!scanInteger(s, m->num, m->big)) return false;
    }

    if (!s.at(s.i, c)) return false;
    ++s.i;
    if (c == '}') return true;
    if (c != ',') return false;
  }
}

// ---- writer -----------------------------------------------------------------

bool printable(const char* s, size_t len) {
  for (size_t k = 0; k < len; ++k) {
    uint8_t c = static_cast<uint8_t>(s[k]);
    if (c < 0x20 || c > 0x7E || c == '"' || c == '\\') return false;
  }
  return true;
}

// A path is "key" or "object.key".
void splitPath(const char* p, const char*& a, size_t& al, const char*& b, size_t& bl, int& dots) {
  const char* dot = std::strchr(p, '.');
  dots = 0;
  a = p;
  b = "";
  bl = 0;
  if (dot == nullptr) {
    al = std::strlen(p);
    return;
  }
  dots = 1;
  al = static_cast<size_t>(dot - p);
  b = dot + 1;
  bl = std::strlen(b);
  if (std::strchr(b, '.') != nullptr) dots = 2;
}

int compareSeg(const char* a, size_t al, const char* b, size_t bl) {
  if (keyLess(a, al, b, bl)) return -1;
  if (keyLess(b, bl, a, al)) return 1;
  return 0;
}

struct Out {
  char* p;
  size_t cap;
  size_t len;
  bool ok;
  void put(const char* s, size_t n) {
    if (!ok || cap - len < n) {
      ok = false;
      return;
    }
    std::memcpy(p + len, s, n);
    len += n;
  }
  void put(char c) { put(&c, 1); }
  void putUint(uint64_t v) {
    char buf[20];
    size_t k = sizeof(buf);
    do {
      buf[--k] = static_cast<char>('0' + v % 10);
      v /= 10;
    } while (v != 0);
    put(buf + k, sizeof(buf) - k);
  }
  void putKey(const char* k, size_t n) {
    put('"');
    put(k, n);
    put("\":", 2);
  }
};

}  // namespace

bool parseCanonical(const char* data, size_t len, JDoc& doc) {
  doc.count = 0;
  doc.total = 0;
  Scan s;
  s.d = data;
  s.n = len;
  s.i = 0;
  s.doc = &doc;
  uint8_t children = 0;
  if (!scanObject(s, 1, -1, children)) return false;
  return s.i == len;
}

MessageBuilder::MessageBuilder() : n_(0), bad_(false) {}

MessageBuilder::Entry* MessageBuilder::add(const char* path, JType type) {
  if (n_ >= kMaxEntries || path == nullptr) {
    bad_ = true;
    return nullptr;
  }
  Entry& e = e_[n_++];
  std::memset(&e, 0, sizeof(e));
  e.path = path;
  e.type = type;
  return &e;
}

void MessageBuilder::addString(const char* path, const char* value) {
  if (value == nullptr) {
    bad_ = true;
    return;
  }
  addString(path, value, std::strlen(value));
}

void MessageBuilder::addString(const char* path, const char* value, size_t len) {
  Entry* e = add(path, JType::String);
  if (e == nullptr) return;
  e->str = value;
  e->strLen = len;
}

void MessageBuilder::addUint(const char* path, uint64_t value) {
  Entry* e = add(path, JType::Integer);
  if (e != nullptr) e->num = value;
}

void MessageBuilder::addBool(const char* path, bool value) {
  Entry* e = add(path, JType::Bool);
  if (e != nullptr) e->flag = value;
}

void MessageBuilder::addUintArray(const char* path, const uint32_t* values, uint8_t n) {
  Entry* e = add(path, JType::Array);
  if (e == nullptr) return;
  if (n > kMaxArray) {
    bad_ = true;
    return;
  }
  for (uint8_t k = 0; k < n; ++k) e->arr[k] = values[k];
  e->arrLen = n;
}

size_t MessageBuilder::write(char* out, size_t cap) const {
  if (bad_) return 0;
  // Validate, then sort entry indices by (object, key) with an insertion sort.
  uint8_t order[kMaxEntries];
  for (uint8_t k = 0; k < n_; ++k) {
    const char *a, *b;
    size_t al, bl;
    int dots;
    splitPath(e_[k].path, a, al, b, bl, dots);
    if (dots > 1 || al == 0 || (dots == 1 && bl == 0) || !printable(a, al) || !printable(b, bl)) return 0;
    if (e_[k].type == JType::String && !printable(e_[k].str, e_[k].strLen)) return 0;
    uint8_t j = k;
    while (j > 0) {
      const char *pa, *pb;
      size_t pal, pbl;
      int pd;
      splitPath(e_[order[j - 1]].path, pa, pal, pb, pbl, pd);
      int c = compareSeg(pa, pal, a, al);
      if (c == 0) {
        if (pd != dots) return 0;  // "x" and "x.y" in one message
        c = compareSeg(pb, pbl, b, bl);
        if (c == 0) return 0;  // duplicate path
      }
      if (c < 0) break;
      order[j] = order[j - 1];
      --j;
    }
    order[j] = k;
  }

  Out o;
  o.p = out;
  o.cap = cap;
  o.len = 0;
  o.ok = true;
  o.put('{');
  const char* open = nullptr;  // the object currently being written
  size_t openLen = 0;
  for (uint8_t k = 0; k < n_; ++k) {
    const Entry& e = e_[order[k]];
    const char *a, *b;
    size_t al, bl;
    int dots;
    splitPath(e.path, a, al, b, bl, dots);
    bool sameObject = open != nullptr && dots == 1 && compareSeg(open, openLen, a, al) == 0;
    if (open != nullptr && !sameObject) {
      o.put('}');
      open = nullptr;
    }
    if (k > 0) o.put(',');
    if (dots == 1) {
      if (!sameObject) {
        o.putKey(a, al);
        o.put('{');
        open = a;
        openLen = al;
      }
      o.putKey(b, bl);
    } else {
      o.putKey(a, al);
    }
    switch (e.type) {
      case JType::String:
        o.put('"');
        o.put(e.str, e.strLen);
        o.put('"');
        break;
      case JType::Integer:
        o.putUint(e.num);
        break;
      case JType::Bool:
        if (e.flag) {
          o.put("true", 4);
        } else {
          o.put("false", 5);
        }
        break;
      case JType::Array:
        o.put('[');
        for (uint8_t v = 0; v < e.arrLen; ++v) {
          if (v > 0) o.put(',');
          o.putUint(e.arr[v]);
        }
        o.put(']');
        break;
      case JType::Object:
        return 0;
    }
  }
  if (open != nullptr) o.put('}');
  o.put('}');
  return o.ok ? o.len : 0;
}

}  // namespace OtaProtocol
