// The executor's artifact download (Firmware Execution): one bounded
// HTTP/1.1 GET over a non-blocking byte-stream socket port, implementing
// OtaExec::Download as a small cooperative state machine. Pure: the socket
// and the clock are the port's (ESP32: an lwIP socket in
// ota/ota_exec_esp.cpp; host tests: fakes).
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.2.3 `url`
// (http only, host <= 63 bytes of DNS labels or dotted IPv4, optional port,
// path /api/ota/artifacts/<sha256>.bin, <= 163 bytes; the codec already
// enforced it), D-9 (trusted Alpha LAN; bounded host/port/path; NO
// redirects), §10.3 D1 (exactly `size` bytes), §8.2 (install_within_s,
// checked by the Core between units), and the Hub's artifact route
// (hub/nodegarden/ota/api.py get_artifact_binary: 200 with Content-Length,
// no chunked encoding for a full GET).
//
// Scheduling (acceptance F1): open() does no I/O. Each read() advances the
// stages in order (connect: start the lookup and connect, then poll it;
// send what the socket takes of the request; receive what has arrived of
// the head; the body), each at most once per call with ONE non-blocking
// socket operation, stopping at the first stage that did not complete; the
// application task pumps MQTT and runs the Core between calls. Nothing here
// waits, spins or allocates. Two timers, both wrap-safe on the 32-bit
// millisecond clock:
//   * acquisition: name resolution, connect, request and the complete
//     response head must finish within `acquire_ms` of open(). The deadline
//     is absolute: bytes arriving do not extend it;
//   * body stall: no body byte for `stall_ms` fails the download (the whole
//     body is bounded by the Core's install_within_s, checked every unit).
// Partial state (request offset, head bytes, carried body bytes) is kept
// across calls; close() drops it and the socket.
//
// What is accepted, nothing else (acceptance F4, RFC 9112 §2-§6 subset):
//   * request: "GET <path> HTTP/1.1", Host, "Accept-Encoding: identity",
//     "Connection: close"; no Range (no resume: a failed download fails);
//   * response head within kHeadMax bytes; every line ends in CRLF (a bare
//     CR or LF anywhere in the head is refused);
//   * status line exactly "HTTP/1.0 " or "HTTP/1.1 ", three digits, SP,
//     reason of SP / HTAB / VCHAR / obs-text; only 200 (a 3xx is never
//     followed; anything else is refused);
//   * each header line: a token name, ':' with no whitespace before it,
//     a value of SP / HTAB / VCHAR / obs-text. No obs-fold: a line starting
//     with SP or HTAB is refused, as is a line without a colon;
//   * exactly one Content-Length, decimal digits only (OWS around them),
//     equal to the bound size; a second Content-Length, even an equal one,
//     is refused; any Transfer-Encoding or Content-Encoding header, whatever
//     its value, is refused;
//   * then at most Content-Length body bytes are handed out; bytes beyond it
//     are never read (some may have arrived with the head; they are dropped).
//
// Memory: the head buffer (kHeadMax, which also holds the request until it
// is sent) is a member; keep the object static.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/ota_exec.h"

namespace OtaHttp {

const size_t kHeadMax = 1024;
const size_t kHostMax = 63;
const uint32_t kAcquireMs = 10000;  // resolve + connect + request + head (bench VERIFY)
const uint32_t kStallMs = 5000;     // no body byte for this long (bench VERIFY)

// Socket::get() results besides a byte count.
const int kNone = 0;         // nothing available now
const int kPeerClosed = -1;  // orderly close, nothing left to read
const int kSockError = -2;   // reset, refused, unreachable, ...

// A non-blocking TCP client. No call may wait for the network.
class Socket {
 public:
  // Starts resolving `host` and connecting to it. False: refused at once.
  virtual bool start(const char* host, uint16_t port) = 0;
  // Progress of start(): 1 connected, 0 not yet, < 0 failed.
  virtual int ready() = 0;
  // Bytes of `data` the socket took now (0: none now), < 0 failed.
  virtual int put(const uint8_t* data, size_t n) = 0;
  // > 0 bytes read; kNone, kPeerClosed or kSockError.
  virtual int get(uint8_t* buf, size_t cap) = 0;
  virtual void stop() = 0;
  virtual uint32_t nowMs() = 0;  // monotonic milliseconds (wraps)

 protected:
  ~Socket() {}
};

struct Url {
  char host[kHostMax + 1];
  uint16_t port;
  const char* path;  // into the parsed string
};

// http://<host>[:<port>]<path>; false for anything else.
bool parseUrl(const char* url, Url* out);

// The response head [head, head + len), which ends with its blank line:
// true when it is a 200 with exactly one Content-Length == expected_len and
// no encoding, under the grammar above. *status: the status code parsed (0
// if none).
bool parseHead(const uint8_t* head, size_t len, uint32_t expected_len, int* status);

class Get : public OtaExec::Download {
 public:
  explicit Get(Socket& s, uint32_t acquire_ms = kAcquireMs, uint32_t stall_ms = kStallMs)
      : s_(s), acquire_(acquire_ms), stall_(stall_ms) {}
  Get(const Get&) = delete;
  Get& operator=(const Get&) = delete;

  bool open(const char* url, uint32_t expected_len) override;
  int read(uint8_t* buf, size_t cap) override;
  void close() override;

  // Diagnostics of the current / last GET: the status code (0 if none was
  // parsed) and whether the response head was accepted.
  int status() const { return status_; }
  bool headAccepted() const { return stage_ == Stage::Body; }

 private:
  enum class Stage : uint8_t { Closed, Connect, Send, Head, Body, Failed };
  int fail();
  int connect();
  int send();
  int head();
  int body(uint8_t* buf, size_t cap);

  Socket& s_;
  const uint32_t acquire_, stall_;
  Stage stage_ = Stage::Closed;
  bool started_ = false;  // Socket::start() called for this GET
  int status_ = 0;
  uint32_t t0_ = 0, last_ = 0;
  uint32_t remaining_ = 0, expected_ = 0;
  char host_[kHostMax + 1] = {};
  uint16_t port_ = 0;
  size_t req_len_ = 0, req_off_ = 0;
  size_t len_ = 0;  // head bytes received
  size_t carry_off_ = 0, carry_len_ = 0;
  uint8_t head_[kHeadMax] = {};
};

}  // namespace OtaHttp
