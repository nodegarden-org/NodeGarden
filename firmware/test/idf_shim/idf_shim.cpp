// Host shim of the IDF OTA / partition / HTTP-client APIs. See idf_shim.h.
#include "idf_shim.h"

#include "esp_system.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"

#include <Arduino.h>

#include <algorithm>
#include <cstring>
#include <fstream>

#include "lwip/dns.h"
#include "lwip/priv/tcpip_priv.h"
#include "lwip/sockets.h"

#include "ota/image_identity.h"

namespace IdfShim {

namespace {

Device g_dev;
esp_partition_t g_parts[3] = {
    {nullptr, ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_OTA, 0xE000, 0x2000, "otadata", false},
    {nullptr, ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_0, 0x10000, 0x140000, "app0", false},
    {nullptr, ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_1, 0x150000, 0x140000, "app1", false},
};

int index(const esp_partition_t* p) {
  for (int i = 0; i < 3; ++i)
    if (p == &g_parts[i]) return i;
  return -1;
}

void program(int part, uint32_t off, const uint8_t* data, size_t n) {
  std::memcpy(&g_dev.flash[g_parts[part].address + off], data, n);
  g_dev.programmed[part] += n;
  g_dev.dirty = true;
}

void put32(uint8_t* p, uint32_t v) {
  for (int i = 0; i < 4; ++i) p[i] = static_cast<uint8_t>(v >> (8 * i));
}
uint32_t get32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
         static_cast<uint32_t>(p[3]) << 24;
}

void writeEntry(int sector, uint32_t seq, uint32_t state) {
  uint8_t e[32];
  std::memset(e, 0xFF, sizeof e);
  put32(e, seq);
  put32(e + 24, state);
  put32(e + 28, seqCrc(seq));
  std::memset(&g_dev.flash[0xE000 + sector * 0x1000], 0xFF, 0x1000);  // erase, then program
  program(0, sector * 0x1000, e, sizeof e);
  ++g_dev.otadata_writes;
}

struct Reader : OtaImage::FlashReader {
  int part;
  explicit Reader(int p) : part(p) {}
  bool read(uint32_t off, uint8_t* buf, size_t n) override {
    if (off + n > g_parts[part].size) return false;
    std::memcpy(buf, &g_dev.flash[g_parts[part].address + off], n);
    return true;
  }
};

// The structural verification esp_ota_end / set_boot run (esp_image_verify
// stand-in: the accepted H(R) parser plus the appended digest).
bool verifies(int part) {
  Reader r(part);
  static uint8_t chunk[1024];
  return OtaImage::measure(r, g_parts[part].size, chunk, sizeof chunk).result == OtaImage::Result::Ok;
}

struct Active {
  int sector;
  uint32_t seq;
};

bool selectable(int sector, uint32_t* seq) {
  const uint8_t* e = &g_dev.flash[0xE000 + sector * 0x1000];
  const uint32_t s = get32(e), st = get32(e + 24);
  if (s == 0xFFFFFFFFu || get32(e + 28) != seqCrc(s) || st == 3 || st == 4) return false;
  *seq = s;
  return true;
}

// ---- post-boot: the entry as the pinned code reads it ----------------------------

struct Entry {
  uint32_t seq, state, crc;
};

Entry entry(int sector) {
  const uint8_t* e = &g_dev.flash[0xE000 + sector * 0x1000];
  return {get32(e), get32(e + 24), get32(e + 28)};
}

bool crcOk(const Entry& e) { return e.crc == seqCrc(e.seq); }
// bootloader_common_ota_select_invalid / _valid.
bool invalid(const Entry& e) { return e.seq == 0xFFFFFFFFu || e.state == 3 || e.state == 4; }
bool valid(const Entry& e) { return !invalid(e) && crcOk(e); }

// bootloader_common_get_active_otadata: both valid -> the higher seq (sector
// 0 on a tie); else the first valid; else -1.
int active() {
  const Entry a = entry(0), b = entry(1);
  const bool va = valid(a), vb = valid(b);
  if (va && vb) return std::max(a.seq, b.seq) == a.seq ? 0 : 1;
  return va ? 0 : vb ? 1 : -1;
}

// write_otadata / rewrite_ota_seq: the struct as held (seq, label, state,
// crc), the sector erased first, then programmed.
void rewriteState(int sector, uint32_t state) {
  uint8_t e[32];
  std::memcpy(e, &g_dev.flash[0xE000 + sector * 0x1000], 32);
  put32(e + 24, state);
  std::memset(&g_dev.flash[0xE000 + sector * 0x1000], 0xFF, 0x1000);
  g_dev.dirty = true;
  program(0, sector * 0x1000, e, sizeof e);
  ++g_dev.otadata_writes;
}

// The bootloader can load slot `s` (esp_image_load stand-in).
bool loads(int s) { return !g_dev.unbootable[s] && verifies(1 + s); }

// An in-place rewrite of the active entry with the knobs of `how`.
esp_err_t rewriteActive(int sector, uint32_t state, IdfShim::Rewrite how) {
  using IdfShim::Rewrite;
  if (how == Rewrite::ErrorNoWrite) return ESP_FAIL;
  if (how == Rewrite::OkNoWrite) return ESP_OK;
  if (how == Rewrite::EraseOnly) {
    std::memset(&g_dev.flash[0xE000 + sector * 0x1000], 0xFF, 0x1000);
    g_dev.dirty = true;
    ++g_dev.otadata_writes;
    return ESP_FAIL;
  }
  rewriteState(sector, state);
  return how == Rewrite::ErrorAfterWrite ? ESP_FAIL : ESP_OK;
}

}  // namespace

int bootloaderBoot() {
  ++g_dev.boots;
  g_dev.restart_requested = false;
  // CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE: an unconfirmed trial ends here.
  for (int i = 0; i < 2; ++i)
    if (entry(i).state == 1) rewriteState(i, 4);
  int start;  // boot_index
  bool initial = false;
  int sector = -1;
  if (invalid(entry(0)) && invalid(entry(1))) {
    start = 0;  // no factory app: try ota_0
    const Entry a = entry(0), b = entry(1);
    initial = (a.seq == 0xFFFFFFFFu || !crcOk(a)) && (b.seq == 0xFFFFFFFFu || !crcOk(b));
  } else {
    sector = active();
    if (sector < 0) {
      start = -1;  // FACTORY_INDEX: absent, so the forward scan starts at ota_0
    } else {
      start = static_cast<int>((entry(sector).seq - 1u) % 2u);
      if (entry(sector).state == 0) rewriteState(sector, 1);  // NEW -> PENDING_VERIFY
    }
  }
  // bootloader_utility_load_boot_image: start, then down, then up.
  int loaded = -1;
  for (int i = start; i >= 0 && loaded < 0; --i)
    if (loads(i)) loaded = i;
  for (int i = start + 1; i < 2 && loaded < 0; ++i)
    if (loads(i)) loaded = i;
  if (loaded < 0) return -1;
  if (initial) setEntry(0, static_cast<uint32_t>(loaded) + 1u, 2);  // set_actual_ota_seq
  g_dev.running = loaded;
  return loaded;
}

bool save(const std::string& path) {
  std::ofstream f(path, std::ios::binary | std::ios::trunc);
  // The running slot, the persistent load faults, then the flash.
  const char r[3] = {static_cast<char>(g_dev.running), static_cast<char>(g_dev.unbootable[0]),
                     static_cast<char>(g_dev.unbootable[1])};
  f.write(r, 3);
  f.write(reinterpret_cast<const char*>(g_dev.flash.data()), static_cast<std::streamsize>(g_dev.flash.size()));
  if (f) g_dev.dirty = false;
  return static_cast<bool>(f);
}

bool load(const std::string& path) {
  std::ifstream f(path, std::ios::binary);
  char r[3] = {0, 0, 0};
  if (!f.read(r, 3)) return false;
  std::vector<uint8_t> flash(0x400000);
  if (!f.read(reinterpret_cast<char*>(flash.data()), static_cast<std::streamsize>(flash.size()))) return false;
  g_dev.flash.swap(flash);
  g_dev.running = r[0] == 1 ? 1 : 0;
  g_dev.unbootable[0] = r[1] != 0;
  g_dev.unbootable[1] = r[2] != 0;
  g_dev.dirty = false;
  return true;
}

Device& dev() { return g_dev; }

uint32_t seqCrc(uint32_t seq) {
  uint8_t b[4];
  put32(b, seq);
  uint32_t c = 0;
  for (int i = 0; i < 4; ++i) {
    c ^= b[i];
    for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return ~c;
}

void reset() {
  g_dev = Device();
  g_dev.flash.assign(0x400000, 0xFF);
  setEntry(0, 1, 2);
  blankEntry(1);
  std::memset(g_dev.programmed, 0, sizeof g_dev.programmed);
  g_dev.otadata_writes = 0;
  resetNet();
}

void setEntry(int sector, uint32_t seq, uint32_t state) {
  writeEntry(sector, seq, state);
}

void blankEntry(int sector) { std::memset(&g_dev.flash[0xE000 + sector * 0x1000], 0xFF, 0x1000); }

void rawEntry(int sector, uint8_t out[32]) { std::memcpy(out, &g_dev.flash[0xE000 + sector * 0x1000], 32); }

const esp_partition_t* part(int i) { return &g_parts[i]; }

std::vector<uint8_t> slot(int s, uint32_t len) {
  const uint32_t a = g_parts[1 + s].address;
  return std::vector<uint8_t>(g_dev.flash.begin() + a, g_dev.flash.begin() + a + len);
}

}  // namespace IdfShim

using IdfShim::g_dev;
using IdfShim::g_parts;

// ---- esp_partition ---------------------------------------------------------------

const esp_partition_t* esp_partition_find_first(esp_partition_type_t type, esp_partition_subtype_t subtype,
                                                const char* label) {
  for (int i = 0; i < 3; ++i)
    if (g_parts[i].type == type && g_parts[i].subtype == subtype &&
        (label == nullptr || std::strcmp(label, g_parts[i].label) == 0))
      return &g_parts[i];
  return nullptr;
}

esp_err_t esp_partition_read(const esp_partition_t* p, size_t off, void* dst, size_t n) {
  const int i = IdfShim::index(p);
  if (i < 0 || off + n > p->size) return ESP_ERR_INVALID_ARG;
  if (i > 0 && g_dev.read_fail_at >= 0 && static_cast<long>(off + n) > g_dev.read_fail_at) return ESP_FAIL;
  if (i == 0 && g_dev.otadata_read_fail) return ESP_FAIL;
  std::memcpy(dst, &g_dev.flash[p->address + off], n);
  if (i > 0 && g_dev.on_app_read != nullptr) g_dev.on_app_read();
  return ESP_OK;
}

// ---- esp_ota_ops ---------------------------------------------------------------------

const esp_partition_t* esp_ota_get_running_partition(void) { return &g_parts[1 + g_dev.running]; }

const esp_partition_t* esp_ota_get_next_update_partition(const esp_partition_t*) {
  return &g_parts[1 + (1 - g_dev.running)];
}

esp_err_t esp_ota_begin(const esp_partition_t* p, size_t size, esp_ota_handle_t* h) {
  ++g_dev.begins;
  const int i = IdfShim::index(p);
  if (i < 1) return ESP_ERR_INVALID_ARG;
  if (i == 1 + g_dev.running) return ESP_ERR_OTA_PARTITION_CONFLICT;
  if (size != OTA_WITH_SEQUENTIAL_WRITES && size != OTA_SIZE_UNKNOWN && size > p->size) return ESP_ERR_INVALID_SIZE;
  if (g_dev.begin_fail) return ESP_FAIL;
  g_dev.handle_open = true;
  g_dev.pos = 0;
  g_dev.target = i - 1;
  *h = 7;
  return ESP_OK;
}

esp_err_t esp_ota_write(esp_ota_handle_t h, const void* data, size_t n) {
  ++g_dev.writes;
  if (h != 7 || !g_dev.handle_open) return ESP_ERR_INVALID_ARG;
  const uint8_t* d = static_cast<const uint8_t*>(data);
  if (g_dev.pos == 0 && n > 0 && d[0] != 0xE9) return ESP_ERR_OTA_VALIDATE_FAILED;
  const int part = 1 + g_dev.target;
  if (g_dev.pos + n > g_parts[part].size) return ESP_ERR_INVALID_SIZE;
  size_t k = n;
  bool fail = false;
  if (g_dev.write_fail_at >= 0 && static_cast<long>(g_dev.pos + n) > g_dev.write_fail_at) {
    k = n / 2;  // a partial program before the failure
    fail = true;
  }
  for (size_t i = 0; i < k; ++i) {
    const uint32_t off = g_dev.pos + static_cast<uint32_t>(i);
    if (off % 0x1000 == 0) std::memset(&g_dev.flash[g_parts[part].address + off], 0xFF, 0x1000);  // sequential erase
    IdfShim::program(part, off, d + i, 1);
  }
  g_dev.pos += static_cast<uint32_t>(k);
  return fail ? ESP_FAIL : ESP_OK;
}

esp_err_t esp_ota_end(esp_ota_handle_t h) {
  ++g_dev.ends;
  if (h != 7 || !g_dev.handle_open) return ESP_ERR_INVALID_ARG;
  g_dev.handle_open = false;
  if (g_dev.end_fail || !IdfShim::verifies(1 + g_dev.target)) return ESP_ERR_OTA_VALIDATE_FAILED;
  if (g_dev.corrupt_after_end) g_dev.flash[g_parts[1 + g_dev.target].address + 100] ^= 0x01;
  return ESP_OK;
}

esp_err_t esp_ota_abort(esp_ota_handle_t h) {
  ++g_dev.aborts;
  if (h != 7 || !g_dev.handle_open) return ESP_ERR_INVALID_ARG;
  g_dev.handle_open = false;
  return ESP_OK;
}

esp_err_t esp_ota_set_boot_partition(const esp_partition_t* p) {
  ++g_dev.set_boots;
  const int i = IdfShim::index(p);
  if (i < 1) return ESP_ERR_INVALID_ARG;
  if (!IdfShim::verifies(i)) return ESP_ERR_OTA_VALIDATE_FAILED;
  using IdfShim::SetBoot;
  if (g_dev.set_boot == SetBoot::ErrorNoWrite) return ESP_FAIL;
  if (g_dev.set_boot == SetBoot::OkNoWrite) return ESP_OK;
  uint32_t s0 = 0, s1 = 0;
  const bool a0 = IdfShim::selectable(0, &s0), a1 = IdfShim::selectable(1, &s1);
  if (!a0 && !a1) return ESP_ERR_OTA_SELECT_INFO_INVALID;
  const int active = a0 && (!a1 || s0 >= s1) ? 0 : 1;
  const uint32_t seq = active == 0 ? s0 : s1;
  const uint32_t base = static_cast<uint32_t>(i - 1 + 1) % 2u;
  const uint32_t next = seq <= base ? base : base + 2u * ((seq - base + 1u) / 2u);
  const int sector = 1 - active;
  if (g_dev.set_boot == SetBoot::EraseOnly) {
    IdfShim::blankEntry(sector);
    ++g_dev.otadata_writes;
    return ESP_FAIL;
  }
  IdfShim::setEntry(sector, g_dev.set_boot == SetBoot::ForeignSeq ? g_dev.foreign_seq : next, 0 /* NEW */);
  return g_dev.set_boot == SetBoot::ErrorAfterWrite ? ESP_FAIL : ESP_OK;
}

// ---- post-boot: app_update as pinned esp_ota_ops.c -------------------------------

esp_err_t esp_ota_get_state_partition(const esp_partition_t* p, esp_ota_img_states_t* st) {
  if (p == nullptr || st == nullptr) return ESP_ERR_INVALID_ARG;
  const int i = IdfShim::index(p);
  if (i < 1) return ESP_ERR_NOT_SUPPORTED;
  if (g_dev.state_read_fail != 0) {
    if (g_dev.state_read_fail > 0) --g_dev.state_read_fail;
    return ESP_ERR_NOT_FOUND;
  }
  for (int s = 0; s < 2; ++s) {
    const IdfShim::Entry e = IdfShim::entry(s);
    if (static_cast<int>((e.seq - 1u) % 2u) == i - 1 && IdfShim::crcOk(e)) {
      *st = static_cast<esp_ota_img_states_t>(e.state);
      return ESP_OK;
    }
  }
  return ESP_ERR_NOT_FOUND;
}

// esp_ota_current_ota_is_workable(true): the ACTIVE entry, whichever image runs.
esp_err_t esp_ota_mark_app_valid_cancel_rollback(void) {
  ++g_dev.mark_valids;
  const int a = IdfShim::active();
  if (a < 0) return ESP_FAIL;  // "Running firmware is factory"
  if (IdfShim::entry(a).state == 2) return ESP_OK;
  return IdfShim::rewriteActive(a, 2, g_dev.mark_valid);
}

bool esp_ota_check_rollback_is_possible(void) {
  const int a = IdfShim::active();
  if (a < 0) return false;
  const int last = 1 - a;
  const IdfShim::Entry e = IdfShim::entry(last);
  if (!IdfShim::valid(e)) return false;  // no factory app
  return IdfShim::loads(static_cast<int>((e.seq - 1u) % 2u));
}

// esp_ota_current_ota_is_workable(false): on success the device restarts; the
// shim records it and returns ESP_OK (the device never returns).
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot(void) {
  ++g_dev.mark_invalids;
  const int a = IdfShim::active();
  if (a < 0) return ESP_FAIL;
  if (!esp_ota_check_rollback_is_possible()) return ESP_ERR_OTA_ROLLBACK_FAILED;
  const esp_err_t e = IdfShim::rewriteActive(a, 3, g_dev.mark_invalid);
  if (e != ESP_OK) return e;
  g_dev.restart_requested = true;
  return ESP_OK;
}

// ---- the artifact server behind the lwIP socket ------------------------------------

std::string IdfShim::Http::response() const {
  std::string r = raw_head;
  if (r.empty()) {
    r = "HTTP/1.1 " + std::to_string(status) + (status == 200 ? " OK" : " X") + "\r\n";
    if (content_length != -1)
      r += "content-length: " + std::to_string(content_length == -2 ? static_cast<long>(body.size()) : content_length) +
           "\r\n";
    r += "etag: \"x\"\r\naccept-ranges: bytes\r\n" + extra_headers + "\r\n";
  }
  r.append(reinterpret_cast<const char*>(body.data()), body.size());
  return r;
}

size_t IdfShim::Http::headLen() const { return response().size() - body.size(); }

// One socket (one GET at a time, as the executor uses it) and one lookup.
namespace {

const int kFd = 7;

struct Sock {
  bool open = false, nonblock = false, connecting = false, connected = false;
  uint32_t t_connect = 0, t_connected = 0, next_at = 0;
  bool requested = false;
  long served = 0;
};
Sock g_sock;

struct Lookup {
  bool pending = false;
  uint32_t at = 0;
  dns_found_callback cb = nullptr;
  void* arg = nullptr;
  std::string name;
};
Lookup g_lookup;

uint32_t now() { return static_cast<uint32_t>(millis()); }
bool since(uint32_t t, uint32_t span) { return static_cast<uint32_t>(now() - t) >= span; }

// Bytes the server will still send now or later (0: none ever).
long sendable(long served) {
  const IdfShim::Http& h = g_dev.http;
  const long head = static_cast<long>(h.headLen()), total = static_cast<long>(h.response().size());
  long limit = total;
  if (h.drop_at >= 0) limit = std::min(limit, head + h.drop_at);
  if (h.eof_at >= 0) limit = std::min(limit, head + h.eof_at);
  return std::max(0L, limit - served);
}

// The peer has closed: everything up to an eof_at was sent, or all of it
// (Connection: close). A drop_at stalls with the connection open.
bool peerClosed() {
  const IdfShim::Http& h = g_dev.http;
  if (h.eof_at >= 0 && g_sock.served >= static_cast<long>(h.headLen()) + h.eof_at) return true;
  return h.drop_at < 0 && g_sock.served >= static_cast<long>(h.response().size());
}

bool connectDone() {
  const IdfShim::Http& h = g_dev.http;
  return g_sock.connecting && !h.connect_never && since(g_sock.t_connect, h.connect_ms);
}

int fault(int e) {
  errno = e;
  return -1;
}

}  // namespace

void IdfShim::resetNet() {
  g_sock = Sock();
  g_lookup = Lookup();
}

err_t dns_gethostbyname_addrtype(const char* hostname, ip_addr_t* addr, dns_found_callback found, void* arg,
                                 uint8_t type) {
  IdfShim::Http& h = g_dev.http;
  ++h.lookups;
  h.host = hostname != nullptr ? hostname : "";
  if (type != LWIP_DNS_ADDRTYPE_IPV4 || h.dns == IdfShim::Http::Dns::Fail) return ERR_VAL;
  if (h.dns == IdfShim::Http::Dns::Now) {
    std::memset(addr, 0, sizeof *addr);
    addr->u_addr.ip4.addr = htonl(0x0A000007);
    return ERR_OK;
  }
  g_lookup.pending = true;
  g_lookup.at = now() + h.dns_ms;
  g_lookup.cb = found;
  g_lookup.arg = arg;
  g_lookup.name = h.host;
  return ERR_INPROGRESS;
}

err_t tcpip_api_call(tcpip_api_call_fn fn, tcpip_api_call_data* call) {
  const IdfShim::Http& h = g_dev.http;
  if (g_lookup.pending && h.dns == IdfShim::Http::Dns::Later && static_cast<int32_t>(now() - g_lookup.at) >= 0) {
    g_lookup.pending = false;
    ip_addr_t a;
    std::memset(&a, 0, sizeof a);
    a.u_addr.ip4.addr = htonl(0x0A000007);
    g_lookup.cb(g_lookup.name.c_str(), h.dns_no_address ? nullptr : &a, g_lookup.arg);
  }
  call->err = fn(call);
  return call->err;
}

int lwip_socket(int domain, int type, int) {
  if (domain != AF_INET || type != SOCK_STREAM) return fault(EINVAL);
  if (g_sock.open) return fault(EMFILE);
  g_sock = Sock();
  g_sock.open = true;
  ++g_dev.http.live;
  return kFd;
}

int lwip_fcntl(int s, int cmd, int val) {
  if (s != kFd || !g_sock.open) return fault(EBADF);
  if (cmd == F_GETFL) return g_sock.nonblock ? O_NONBLOCK : 0;
  if (cmd == F_SETFL) {
    g_sock.nonblock = (val & O_NONBLOCK) != 0;
    return 0;
  }
  return fault(EINVAL);
}

int lwip_connect(int s, const struct sockaddr* name, socklen_t len) {
  IdfShim::Http& h = g_dev.http;
  if (s != kFd || !g_sock.open || name == nullptr || len < sizeof(sockaddr_in)) return fault(EBADF);
  ++h.opens;
  if (!g_sock.nonblock) ++h.blocking;  // a blocking connect waits for the handshake
  h.port = ntohs(reinterpret_cast<const sockaddr_in*>(name)->sin_port);
  h.request.clear();
  g_sock.connecting = true;
  g_sock.t_connect = now();
  return fault(EINPROGRESS);
}

int lwip_select(int maxfdp1, fd_set* r, fd_set* w, fd_set* x, struct timeval* timeout) {
  IdfShim::Http& h = g_dev.http;
  ++h.polls;
  if (timeout == nullptr || timeout->tv_sec != 0 || timeout->tv_usec != 0) ++h.blocking;
  if (r != nullptr) FD_ZERO(r);
  if (x != nullptr) FD_ZERO(x);
  if (maxfdp1 <= kFd || w == nullptr || !FD_ISSET(kFd, w)) return 0;
  if (connectDone() || g_sock.connected) return 1;
  FD_ZERO(w);
  return 0;
}

int lwip_getsockopt(int s, int level, int opt, void* val, socklen_t* len) {
  if (s != kFd || !g_sock.open || level != SOL_SOCKET || opt != SO_ERROR || *len < sizeof(int)) return fault(EINVAL);
  int err = 0;
  if (g_sock.connecting && connectDone()) {
    if (g_dev.http.open_fail) {
      err = ECONNREFUSED;
    } else {
      g_sock.connecting = false;
      g_sock.connected = true;
      g_sock.t_connected = now();
    }
  }
  std::memcpy(val, &err, sizeof err);
  return 0;
}

int lwip_send(int s, const void* data, size_t n, int flags) {
  IdfShim::Http& h = g_dev.http;
  if (s != kFd || !g_sock.open) return fault(EBADF);
  ++h.sends;
  if ((flags & MSG_DONTWAIT) == 0 && !g_sock.nonblock) ++h.blocking;
  if (!g_sock.connected) return fault(ENOTCONN);
  if (!since(g_sock.t_connected, h.send_ms)) return fault(EAGAIN);
  const size_t k = h.send_max > 0 ? std::min(n, h.send_max) : n;
  h.request.append(static_cast<const char*>(data), k);
  if (h.request.find("\r\n\r\n") != std::string::npos) g_sock.requested = true;
  return static_cast<int>(k);
}

int lwip_recv(int s, void* buf, size_t cap, int flags) {
  IdfShim::Http& h = g_dev.http;
  if (s != kFd || !g_sock.open) return fault(EBADF);
  ++h.reads;
  if ((flags & MSG_DONTWAIT) == 0 && !g_sock.nonblock) ++h.blocking;
  if (!g_sock.connected) return fault(ENOTCONN);
  long n = g_sock.requested ? sendable(g_sock.served) : 0;
  if (n == 0) return peerClosed() && g_sock.requested ? 0 : fault(EAGAIN);
  const bool gapped = h.gap_ms > 0 && g_sock.served >= h.gap_from;
  if (gapped) {
    if (static_cast<int32_t>(now() - g_sock.next_at) < 0) return fault(EAGAIN);
    n = std::min<long>(n, static_cast<long>(h.gap_bytes));
  }
  if (h.max_chunk > 0) n = std::min<long>(n, h.max_chunk);
  n = std::min<long>(n, static_cast<long>(cap));
  const std::string r = h.response();
  std::memcpy(buf, r.data() + g_sock.served, static_cast<size_t>(n));
  g_sock.served += n;
  if (gapped) g_sock.next_at = now() + h.gap_ms;
  return static_cast<int>(n);
}

int lwip_close(int s) {
  if (s != kFd || !g_sock.open) return fault(EBADF);
  --g_dev.http.live;
  g_sock = Sock();
  return 0;
}

// ---- esp_timer / esp_restart / esp_task_wdt (the startup backstop) ----------

// A created timer: its arguments outlive IdfShim::reset() (a firmware static
// handle does too). A small pool; esp_timer_delete frees a slot.
struct esp_timer {
  esp_timer_cb_t cb;
  void* arg;
  bool used;
};

namespace {
esp_timer g_timers[4];
esp_timer* g_started = nullptr;
}  // namespace

esp_err_t esp_timer_create(const esp_timer_create_args_t* args, esp_timer_handle_t* out) {
  ++IdfShim::dev().timer_creates;
  if (IdfShim::dev().timer_fault == 1) return ESP_ERR_NO_MEM;
  for (esp_timer& t : g_timers) {
    if (t.used) continue;
    t = {args->callback, args->arg, true};
    *out = &t;
    return ESP_OK;
  }
  return ESP_ERR_NO_MEM;
}

esp_err_t esp_timer_start_once(esp_timer_handle_t timer, uint64_t timeout_us) {
  IdfShim::dev().timer_due_us = timeout_us;
  if (IdfShim::dev().timer_fault == 2) return ESP_ERR_INVALID_STATE;
  ++IdfShim::dev().timer_starts;
  IdfShim::dev().timer_running = true;
  g_started = timer;
  return ESP_OK;
}

esp_err_t esp_timer_stop(esp_timer_handle_t timer) {
  ++IdfShim::dev().timer_stops;
  if (g_started == timer && IdfShim::dev().timer_fire_on_stop) IdfShim::fireTimer();
  if (g_started == timer) IdfShim::dev().timer_running = false;
  return ESP_OK;
}

esp_err_t esp_timer_delete(esp_timer_handle_t timer) {
  if (g_started == timer) {
    g_started = nullptr;
    IdfShim::dev().timer_running = false;
  }
  timer->used = false;
  return ESP_OK;
}

int64_t esp_timer_get_time(void) { return IdfShim::dev().time_us; }

void esp_restart(void) { ++IdfShim::dev().restarts; }

esp_err_t esp_task_wdt_status(TaskHandle_t) { return IdfShim::dev().wdt_enrolled ? ESP_OK : ESP_ERR_NOT_FOUND; }

bool IdfShim::fireTimer() {
  if (!dev().timer_running || g_started == nullptr) return false;
  dev().timer_running = false;
  g_started->cb(g_started->arg);
  return true;
}
