#include "ota_inbound.h"

#include <cstring>

namespace OtaInbound {

namespace {

const size_t kMaxLevels = 4;  // the deepest accepted topic

bool levelIs(const char* s, size_t len, const char* word) {
  return std::strlen(word) == len && std::memcmp(s, word, len) == 0;
}

TopicInfo refuse(TopicError e) {
  TopicInfo t;
  t.kind = TopicKind::Invalid;
  t.error = e;
  return t;
}

TopicInfo accept(TopicKind k) {
  TopicInfo t;
  t.kind = k;
  t.error = TopicError::None;
  return t;
}

// ---- top-level JSON walk (classifyCommand) ---------------------------------
//
// Not a validator: it walks the members of the top-level object only far
// enough to find `cmd` and `ota_v`, in the lexical terms ArduinoJson (the
// legacy parser) uses: strings in '"' or '\'', backslash escapes, nested
// objects/arrays, bare tokens. Every byte it does not understand ends the walk
// as Ambiguous. Bounded by one pass over the bytes.

struct Scan {
  const uint8_t* p;
  size_t n;
  size_t i;
};

void skipWs(Scan& s) {
  while (s.i < s.n && (s.p[s.i] == ' ' || s.p[s.i] == '\t' || s.p[s.i] == '\n' || s.p[s.i] == '\r')) ++s.i;
}

bool peek(const Scan& s, uint8_t c) { return s.i < s.n && s.p[s.i] == c; }

bool atQuote(const Scan& s) { return peek(s, '"') || peek(s, '\''); }

// A byte of a number, true/false/null or an ArduinoJson unquoted string.
bool isBare(uint8_t c) {
  return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
         c == '_' || c == '+' || c == '-' || c == '.';
}

// At a quote: reads a string up to the same quote. `raw` is true iff it is
// '"'-quoted and contains no escape, in which case [start, start + len) are
// exactly the bytes ArduinoJson would decode it to.
bool readString(Scan& s, size_t& start, size_t& len, bool& raw) {
  if (!atQuote(s)) return false;
  const uint8_t quote = s.p[s.i];
  ++s.i;
  start = s.i;
  raw = quote == '"';
  while (s.i < s.n) {
    const uint8_t c = s.p[s.i];
    if (c == quote) {
      len = s.i - start;
      ++s.i;
      return true;
    }
    if (c == '\\') {
      raw = false;
      if (s.n - s.i < 2) return false;
      s.i += 2;
      continue;
    }
    ++s.i;
  }
  return false;
}

bool skipValue(Scan& s) {
  size_t start, len;
  bool raw;
  if (atQuote(s)) return readString(s, start, len, raw);
  if (peek(s, '{') || peek(s, '[')) {
    size_t depth = 0;
    while (s.i < s.n) {
      const uint8_t c = s.p[s.i];
      if (c == '"' || c == '\'') {
        if (!readString(s, start, len, raw)) return false;
        continue;
      }
      if (c == '{' || c == '[') ++depth;
      if (c == '}' || c == ']') {
        --depth;
        if (depth == 0) {
          ++s.i;
          return true;
        }
      }
      ++s.i;
    }
    return false;
  }
  const size_t from = s.i;
  while (s.i < s.n && isBare(s.p[s.i])) ++s.i;
  return s.i > from;
}

enum class KeyName : uint8_t { Other, Cmd, Version, Undecidable };

// The name a key's string body [p, p + len) (as readString delimits it)
// decodes to under ArduinoJson 7.4.3: escapes \" \\ \/ \' \b \f \n \r \t and
// \uXXXX, where a high surrogate emits nothing until a low one follows (so
// "\ud800cmd" is "cmd"). Only "cmd" and "ota_v" matter: at most 6 bytes are
// kept and a non-ASCII code point is kept as one byte that matches neither.
// Undecidable where ArduinoJson could read it differently or not at all: an
// unknown escape, a \u without four hex digits, a NUL.
KeyName keyName(const uint8_t* p, size_t len) {
  static const char kUnescape[] = "\"\"\\\\//''b\bf\fn\nr\rt\t";
  uint8_t name[6];
  size_t n = 0;
  size_t i = 0;
  while (i < len) {
    uint32_t c = p[i++];
    if (c == '\\') {
      if (i == len) return KeyName::Undecidable;
      const uint8_t e = p[i++];
      if (e == 'u') {
        if (len - i < 4) return KeyName::Undecidable;
        c = 0;
        for (size_t k = 0; k < 4; ++k, ++i) {
          const uint8_t h = p[i];
          uint32_t v;
          if (h >= '0' && h <= '9') v = h - '0';
          else if (h >= 'a' && h <= 'f') v = h - 'a' + 10u;
          else if (h >= 'A' && h <= 'F') v = h - 'A' + 10u;
          else return KeyName::Undecidable;
          c = c << 4 | v;
        }
        if (c >= 0xD800 && c < 0xDC00) continue;  // high surrogate: nothing yet
      } else {
        const char* t = kUnescape;
        while (*t != '\0' && static_cast<uint8_t>(*t) != e) t += 2;
        if (*t == '\0') return KeyName::Undecidable;
        c = static_cast<uint8_t>(t[1]);
      }
    }
    if (c == 0) return KeyName::Undecidable;
    if (n < sizeof(name)) name[n++] = c < 0x80 ? static_cast<uint8_t>(c) : 0x80;
  }
  const char* s = reinterpret_cast<const char*>(name);
  if (levelIs(s, n, "cmd")) return KeyName::Cmd;
  if (levelIs(s, n, "ota_v")) return KeyName::Version;
  return KeyName::Other;
}

// The refusal as OtaProtocol::parse leaves it: no kind, no members.
OtaProtocol::Error refuseParsed(OtaProtocol::Parsed& out, OtaProtocol::Error e,
                                const char* field) {
  out.error = e;
  out.kind = OtaProtocol::Kind::None;
  out.variant = "";
  std::strncpy(out.field, field, OtaProtocol::kFieldMax - 1);
  out.field[OtaProtocol::kFieldMax - 1] = '\0';
  out.doc.count = 0;
  out.doc.total = 0;
  return e;
}

bool isOtaCmd(const uint8_t* s, size_t len) {
  const char* v = reinterpret_cast<const char*>(s);
  return levelIs(v, len, "ota") || levelIs(v, len, "ota_authorize") ||
         levelIs(v, len, "ota_receipt");
}

}  // namespace

bool validNodeId(const char* s, size_t len) {
  if (s == nullptr || len != 6) return false;
  for (size_t i = 0; i < len; ++i) {
    const char c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  }
  return true;
}

TopicInfo classifyTopic(const char* topic, const char* selfNodeId) {
  if (topic == nullptr) return refuse(TopicError::Malformed);
  size_t n = 0;
  while (n <= kTopicMax && topic[n] != '\0') ++n;
  if (n == 0 || n > kTopicMax) return refuse(TopicError::Malformed);

  const char* level[kMaxLevels + 1];
  size_t levelLen[kMaxLevels + 1];
  size_t depth = 0;
  size_t start = 0;
  for (size_t i = 0; i <= n; ++i) {
    if (i < n) {
      const unsigned char c = static_cast<unsigned char>(topic[i]);
      if (c < 0x21 || c > 0x7E || c == '+' || c == '#') return refuse(TopicError::Malformed);
      if (c != '/') continue;
    }
    if (i == start) return refuse(TopicError::Malformed);  // empty level
    if (depth == kMaxLevels + 1) return refuse(TopicError::WrongDepth);
    level[depth] = topic + start;
    levelLen[depth] = i - start;
    ++depth;
    start = i + 1;
  }

  if (!levelIs(level[0], levelLen[0], "nodegarden")) return refuse(TopicError::WrongRoot);

  const bool session = depth >= 2 && levelIs(level[1], levelLen[1], "session");
  const bool unprov = depth >= 2 && levelIs(level[1], levelLen[1], "unprovisioned");
  size_t id;  // index of the node_id level
  const char* leaf;
  TopicKind kind;
  if (depth == 3 && !session && !unprov) {
    id = 1;
    leaf = "cmd";
    kind = TopicKind::Cmd;
  } else if (depth == 4 && session) {
    id = 2;
    leaf = "grant";
    kind = TopicKind::SessionGrant;
  } else if (depth == 4 && unprov) {
    id = 2;
    leaf = "cmd";
    kind = TopicKind::UnprovisionedCmd;
  } else {
    return refuse(TopicError::WrongDepth);
  }

  if (!validNodeId(level[id], levelLen[id])) return refuse(TopicError::BadNodeId);
  if (selfNodeId == nullptr || !validNodeId(selfNodeId, std::strlen(selfNodeId)) ||
      std::memcmp(level[id], selfNodeId, 6) != 0) {
    return refuse(TopicError::OtherNode);
  }
  if (!levelIs(level[depth - 1], levelLen[depth - 1], leaf)) {
    return refuse(TopicError::UnsupportedChannel);
  }
  return accept(kind);
}

Command classifyCommand(const uint8_t* data, size_t len) {
  if (data == nullptr) return Command::Ambiguous;
  Scan s = {data, len, 0};
  size_t cmds = 0;
  size_t versions = 0;
  bool otaCmd = false;
  skipWs(s);
  if (!peek(s, '{')) return Command::Ambiguous;
  ++s.i;
  skipWs(s);
  if (peek(s, '}')) return Command::Legacy;  // {}: no command at all
  while (true) {
    size_t keyStart, keyLen;
    bool keyRaw;
    if (!readString(s, keyStart, keyLen, keyRaw)) return Command::Ambiguous;
    // Keys count by what they decode to. A discriminator must be spelled
    // plainly; an ordinary key may use any escape ArduinoJson decodes.
    const KeyName key = keyName(data + keyStart, keyLen);
    if (key == KeyName::Undecidable) return Command::Ambiguous;
    if (key != KeyName::Other && !keyRaw) return Command::Ambiguous;
    const bool isCmd = key == KeyName::Cmd;
    if (isCmd) ++cmds;
    if (key == KeyName::Version) ++versions;
    skipWs(s);
    if (!peek(s, ':')) return Command::Ambiguous;
    ++s.i;
    skipWs(s);
    if (isCmd && atQuote(s)) {
      size_t vStart, vLen;
      bool vRaw;
      if (!readString(s, vStart, vLen, vRaw)) return Command::Ambiguous;
      if (!vRaw) return Command::Ambiguous;  // may decode to an OTA command
      otaCmd = isOtaCmd(data + vStart, vLen);
    } else if (!skipValue(s)) {
      return Command::Ambiguous;
    }
    skipWs(s);
    if (peek(s, '}')) break;
    if (!peek(s, ',')) return Command::Ambiguous;
    ++s.i;
    skipWs(s);
  }
  // ArduinoJson keeps one of duplicate keys; which one must not matter.
  if (cmds > 1 || versions > 1) return Command::Ambiguous;
  if (versions == 0) return Command::Legacy;  // incl. the H3-B `ota` without ota_v
  return otaCmd ? Command::V1 : Command::Ambiguous;  // ota_v without an OTA cmd
}

Decision route(const char* topic, const uint8_t* data, size_t len, const char* selfNodeId) {
  Decision d;
  d.route = Route::Drop;
  d.command = Command::Ambiguous;
  d.channel = OtaProtocol::Channel::Cmd;
  const TopicInfo t = classifyTopic(topic, selfNodeId);
  d.topic = t.kind;
  d.topicError = t.error;
  switch (t.kind) {
    case TopicKind::Invalid:
      break;
    case TopicKind::UnprovisionedCmd:
      // Legacy-only topic: v1 is never valid here, ambiguous never passes.
      d.command = classifyCommand(data, len);
      if (d.command == Command::Legacy) d.route = Route::Legacy;
      break;
    case TopicKind::SessionGrant:
      d.command = Command::V1;
      d.route = Route::V1;
      d.channel = OtaProtocol::Channel::Grant;
      break;
    case TopicKind::Cmd:
      d.command = classifyCommand(data, len);
      if (d.command == Command::Legacy) d.route = Route::Legacy;
      if (d.command == Command::V1) d.route = Route::V1;
      break;
  }
  return d;
}

OtaProtocol::Error parseV1(const Decision& d, const uint8_t* data, size_t len,
                           const char* selfNodeId, OtaProtocol::Parsed& out) {
  if (d.route != Route::V1 || data == nullptr) {
    return refuseParsed(out, OtaProtocol::Error::UnknownMessage, "");
  }
  if (len > OtaProtocol::channelCap(d.channel)) {
    return refuseParsed(out, OtaProtocol::Error::TooLarge, "");
  }
  const OtaProtocol::Error e =
      OtaProtocol::parse(d.channel, reinterpret_cast<const char*>(data), len, out);
  if (e != OtaProtocol::Error::None || d.channel != OtaProtocol::Channel::Grant) return e;
  // Every Grant-channel message requires node_id (§4.5.2, §4.5.3, §4.5.13).
  const char* id = nullptr;
  size_t idLen = 0;
  if (selfNodeId == nullptr || !out.getString("node_id", id, idLen) ||
      idLen != std::strlen(selfNodeId) || std::memcmp(id, selfNodeId, idLen) != 0) {
    return refuseParsed(out, OtaProtocol::Error::BadValue, "topic.node_id");
  }
  return e;
}

const char* topicErrorName(TopicError e) {
  switch (e) {
    case TopicError::None: return "none";
    case TopicError::Malformed: return "malformed";
    case TopicError::WrongRoot: return "wrong_root";
    case TopicError::WrongDepth: return "wrong_depth";
    case TopicError::BadNodeId: return "bad_node_id";
    case TopicError::OtherNode: return "other_node";
    case TopicError::UnsupportedChannel: return "unsupported_channel";
  }
  return "?";
}

const char* dropReason(const Decision& d) {
  if (d.topicError != TopicError::None) return topicErrorName(d.topicError);
  return d.command == Command::V1 ? "v1_on_legacy_topic" : "ambiguous_command";
}

}  // namespace OtaInbound
