// The executor's bounded, cooperative HTTP/1.1 GET. See http_get.h.
#include "ota/http_get.h"

#include <cstring>

namespace OtaHttp {

namespace {

bool elapsed(uint32_t now, uint32_t since, uint32_t span) { return static_cast<uint32_t>(now - since) >= span; }

char lower(char c) { return c >= 'A' && c <= 'Z' ? static_cast<char>(c - 'A' + 'a') : c; }

bool digit(uint8_t c) { return c >= '0' && c <= '9'; }

// RFC 9110 §5.6.2 tchar.
bool tchar(uint8_t c) {
  if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || digit(c)) return true;
  return c != 0 && std::strchr("!#$%&'*+-.^_`|~", c) != nullptr;
}

// SP / HTAB / VCHAR / obs-text: what a reason phrase or a field value may hold.
bool textChar(uint8_t c) { return c == ' ' || c == '\t' || (c >= 0x21 && c != 0x7F); }

bool ows(uint8_t c) { return c == ' ' || c == '\t'; }

// Case-insensitive equality of the field name [p, p + n) with `name` (lower case).
bool named(const uint8_t* p, size_t n, const char* name) {
  if (std::strlen(name) != n) return false;
  for (size_t i = 0; i < n; ++i)
    if (lower(static_cast<char>(p[i])) != name[i]) return false;
  return true;
}

size_t append(uint8_t* buf, size_t at, const char* t) {
  const size_t n = std::strlen(t);
  std::memcpy(buf + at, t, n);
  return at + n;
}

}  // namespace

bool parseUrl(const char* url, Url* out) {
  std::memset(out, 0, sizeof *out);
  if (url == nullptr || std::strncmp(url, "http://", 7) != 0) return false;
  const char* p = url + 7;
  size_t n = 0;
  while (*p != '\0' && *p != ':' && *p != '/') {
    const char c = *p++;
    if (n >= kHostMax || !((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' || c == '-')) return false;
    out->host[n++] = c;
  }
  if (n == 0) return false;
  out->port = 80;
  if (*p == ':') {
    ++p;
    uint32_t port = 0;
    int digits = 0;
    while (*p >= '0' && *p <= '9') {
      port = port * 10 + static_cast<uint32_t>(*p++ - '0');
      if (++digits > 5 || port > 65535) return false;
    }
    if (digits == 0 || port == 0) return false;
    out->port = static_cast<uint16_t>(port);
  }
  if (*p != '/') return false;
  for (const char* q = p; *q != '\0'; ++q)
    if (*q <= ' ' || *q > '~') return false;  // the codec's path is plain ASCII
  out->path = p;
  return true;
}

bool parseHead(const uint8_t* h, size_t len, uint32_t expected_len, int* status) {
  *status = 0;
  // Line structure first: CRLF only, the head ends with the empty line.
  if (len < 4 || h[len - 4] != '\r' || h[len - 3] != '\n' || h[len - 2] != '\r' || h[len - 1] != '\n') return false;
  for (size_t i = 0; i < len; ++i) {
    if (h[i] == '\r' && (i + 1 == len || h[i + 1] != '\n')) return false;  // bare CR
    if (h[i] == '\n' && (i == 0 || h[i - 1] != '\r')) return false;        // bare LF
  }
  // Status line: HTTP/1.x SP 3DIGIT SP reason CRLF.
  const uint8_t* p = h;
  const uint8_t* e = static_cast<const uint8_t*>(std::memchr(p, '\r', len));
  const size_t n = static_cast<size_t>(e - p);
  if (n < 13 || std::memcmp(p, "HTTP/1.", 7) != 0 || (p[7] != '0' && p[7] != '1') || p[8] != ' ' || !digit(p[9]) ||
      !digit(p[10]) || !digit(p[11]) || p[12] != ' ')
    return false;
  for (size_t i = 13; i < n; ++i)
    if (!textChar(p[i])) return false;
  *status = (p[9] - '0') * 100 + (p[10] - '0') * 10 + (p[11] - '0');
  if (*status != 200) return false;  // a redirect (3xx) is never followed
  // Header lines up to the final empty line.
  const uint8_t* const stop = h + len - 2;
  int lengths = 0;
  uint64_t length = 0;
  for (p = e + 2; p < stop; p = e + 2) {
    e = static_cast<const uint8_t*>(std::memchr(p, '\r', static_cast<size_t>(stop - p)));
    if (e == nullptr) return false;
    const uint8_t* c = p;
    while (c < e && tchar(*c)) ++c;
    // A name of at least one tchar, then ':' at once: refuses obs-fold (a
    // leading SP / HTAB), "Name :", and a line without a colon.
    if (c == p || c == e || *c != ':') return false;
    const size_t name_len = static_cast<size_t>(c - p);
    const uint8_t* v = c + 1;
    for (const uint8_t* q = v; q < e; ++q)
      if (!textChar(*q)) return false;
    while (v < e && ows(*v)) ++v;
    const uint8_t* ve = e;
    while (ve > v && ows(ve[-1])) --ve;
    if (named(p, name_len, "content-length")) {
      if (++lengths > 1) return false;  // duplicate framing, even when equal
      int digits = 0;
      for (const uint8_t* q = v; q < ve; ++q) {
        if (!digit(*q) || ++digits > 10) return false;
        length = length * 10 + static_cast<uint64_t>(*q - '0');
      }
      if (digits == 0) return false;
    } else if (named(p, name_len, "transfer-encoding") || named(p, name_len, "content-encoding")) {
      return false;  // only the identity body of exactly Content-Length bytes
    }
  }
  return lengths == 1 && length == expected_len;
}

bool Get::open(const char* url, uint32_t expected_len) {
  close();
  status_ = 0;
  Url u;
  if (expected_len == 0 || !parseUrl(url, &u)) return false;
  // The request, built now into the head buffer (sent from it, then the
  // buffer receives the response): at most 4 + 163 + 17 + 63 + 1 + 5 + 52.
  char port[6];
  size_t k = 0;
  char rev[5];
  uint32_t v = u.port;
  do {
    rev[k++] = static_cast<char>('0' + v % 10);
    v /= 10;
  } while (v != 0);
  for (size_t i = 0; i < k; ++i) port[i] = rev[k - 1 - i];
  port[k] = '\0';
  if (std::strlen(u.path) + std::strlen(u.host) + 160 > kHeadMax) return false;
  size_t at = append(head_, 0, "GET ");
  at = append(head_, at, u.path);
  at = append(head_, at, " HTTP/1.1\r\nHost: ");
  at = append(head_, at, u.host);
  at = append(head_, at, ":");
  at = append(head_, at, port);
  at = append(head_, at, "\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n");
  req_len_ = at;
  req_off_ = 0;
  std::memcpy(host_, u.host, sizeof host_);
  port_ = u.port;
  expected_ = expected_len;
  t0_ = s_.nowMs();
  started_ = false;
  stage_ = Stage::Connect;
  return true;
}

int Get::fail() {
  if (started_) s_.stop();
  started_ = false;
  stage_ = Stage::Failed;
  remaining_ = 0;
  carry_off_ = carry_len_ = 0;
  return OtaExec::kReadFailed;
}

int Get::connect() {
  if (!started_) {
    started_ = true;
    if (!s_.start(host_, port_)) return fail();
  }
  const int r = s_.ready();
  if (r < 0) return fail();
  if (r > 0) stage_ = Stage::Send;
  return OtaExec::kReadPending;
}

int Get::send() {
  const int n = s_.put(head_ + req_off_, req_len_ - req_off_);
  if (n < 0 || static_cast<size_t>(n) > req_len_ - req_off_) return fail();
  req_off_ += static_cast<size_t>(n);
  if (req_off_ == req_len_) {
    len_ = 0;
    stage_ = Stage::Head;
  }
  return OtaExec::kReadPending;
}

int Get::head() {
  if (len_ == kHeadMax) return fail();  // the head does not fit: refused
  const int n = s_.get(head_ + len_, kHeadMax - len_);
  if (n == kNone) return OtaExec::kReadPending;
  if (n < 0 || static_cast<size_t>(n) > kHeadMax - len_) return fail();  // closed or failed before the body
  const size_t from = len_ >= 3 ? len_ - 3 : 0;
  len_ += static_cast<size_t>(n);
  for (size_t i = from + 3; i < len_; ++i) {
    if (head_[i - 3] != '\r' || head_[i - 2] != '\n' || head_[i - 1] != '\r' || head_[i] != '\n') continue;
    const size_t end = i + 1;
    if (!parseHead(head_, end, expected_, &status_)) return fail();
    remaining_ = expected_;
    // Body bytes that arrived with the head are handed out first.
    carry_off_ = end;
    carry_len_ = len_ - end;
    if (carry_len_ > remaining_) carry_len_ = remaining_;
    last_ = s_.nowMs();
    stage_ = Stage::Body;
    return OtaExec::kReadPending;
  }
  return OtaExec::kReadPending;
}

int Get::body(uint8_t* buf, size_t cap) {
  if (cap > remaining_) cap = remaining_;
  if (cap == 0) return fail();  // nothing more is ever handed out
  if (carry_len_ > 0) {
    const size_t n = carry_len_ < cap ? carry_len_ : cap;
    std::memcpy(buf, head_ + carry_off_, n);
    carry_off_ += n;
    carry_len_ -= n;
    remaining_ -= static_cast<uint32_t>(n);
    return static_cast<int>(n);
  }
  const int n = s_.get(buf, cap);
  if (n > 0 && static_cast<size_t>(n) <= cap) {
    remaining_ -= static_cast<uint32_t>(n);
    last_ = s_.nowMs();
    return n;
  }
  if (n == kNone) return elapsed(s_.nowMs(), last_, stall_) ? fail() : OtaExec::kReadPending;
  if (n == kPeerClosed) {
    fail();
    return OtaExec::kReadClosed;  // before Content-Length: the caller's short_body
  }
  return fail();
}

// The stages in order, each at most once per call, stopping at the first
// that did not complete (every operation is non-blocking).
int Get::read(uint8_t* buf, size_t cap) {
  if (stage_ == Stage::Closed || stage_ == Stage::Failed) return OtaExec::kReadFailed;
  if (stage_ != Stage::Body) {
    // Acquisition: one absolute deadline from open(), whatever arrived.
    if (elapsed(s_.nowMs(), t0_, acquire_)) return fail();
    if (stage_ == Stage::Connect && (connect() != OtaExec::kReadPending || stage_ == Stage::Connect))
      return stage_ == Stage::Failed ? OtaExec::kReadFailed : OtaExec::kReadPending;
    if (stage_ == Stage::Send && (send() != OtaExec::kReadPending || stage_ == Stage::Send))
      return stage_ == Stage::Failed ? OtaExec::kReadFailed : OtaExec::kReadPending;
    if (stage_ == Stage::Head && (head() != OtaExec::kReadPending || stage_ == Stage::Head))
      return stage_ == Stage::Failed ? OtaExec::kReadFailed : OtaExec::kReadPending;
  }
  return body(buf, cap);
}

void Get::close() {
  if (started_) s_.stop();
  started_ = false;
  stage_ = Stage::Closed;
  remaining_ = 0;
  req_len_ = req_off_ = len_ = 0;
  carry_off_ = carry_len_ = 0;
}

}  // namespace OtaHttp
