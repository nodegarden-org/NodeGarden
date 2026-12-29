// Host test: Firmware Execution (docs/OTA_FIRMWARE_EXECUTION.md).
//
// The real OtaCore::Core (router, codec, authorizer, builders, coordinator,
// writer, selector), the real OtaExec::Transfer and CandidateCheck, and the
// real ESP32 adapter (src/ota/ota_exec_esp.cpp) compiled against the IDF
// host shim (test/idf_shim: in-memory flash with the partitions.csv layout
// and B-5 otadata, esp_ota_*, an lwIP socket + resolver with fault and
// timing knobs), over a fake NVS store that can fail, tear and be cut (a
// reboot is a new Core over the same store). Every message the Core
// produces is parsed back by the production codec. Expectations come from
// the contract (§4.5.4-§4.5.9, §5.4, §7.3, §7.5, §8.1 T02-T07, §8.2, §9.2,
// §10.3) and the acceptance findings F1-F4, not from the code.
//
// Two clocks, as on the device they are one (millis()): the Core's (the
// `now` of every call, and its executor clock port, both g_coreNow) and the
// socket's (the Arduino.h shim's millis(), which World::run advances 1 ms
// per loop pass). Keeping them apart keeps the Core's deadlines exact while
// network timers run.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -DNG_OTA_EXECUTOR_ESP -I src -I test/idf_shim
//       test/test_ota_execution.cpp test/idf_shim/idf_shim.cpp src/ota/ota_exec_esp.cpp
//       src/ota/ota_exec.cpp src/ota/candidate_image.cpp src/ota/ota_switch.cpp
//       src/ota/image_identity.cpp <OTA core sources> -o /tmp/t && /tmp/t [release.bin]
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "Arduino.h"
#include "idf_shim.h"
#include "ota/candidate_image.h"
#include "ota/http_get.h"
#include "ota/codes.h"
#include "ota/journal_txn.h"
#include "ota/ota_core.h"
#include "ota/ota_exec_esp.h"
#include "ota/ota_inbound.h"
#include "ota/ota_switch.h"
#include "ota/sha256.h"

using namespace OtaJournal;
using OtaCore::Core;
using OtaCore::Intent;
using OtaCore::Step;
using OtaCore::StepEffect;
using OtaProtocol::Parsed;

typedef std::vector<uint8_t> Bytes;

static int failures = 0, checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

static void setupFail(const std::string& what) {
  std::printf("SETUP FAILURE: %s\n", what.c_str());
  std::exit(2);
}

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* kHex = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += kHex[b[i] >> 4];
    s += kHex[b[i] & 15];
  }
  return s;
}

static std::string shaHex(const Bytes& b) {
  char out[65];
  OtaProtocol::sha256Hex(b.data(), b.size(), out);
  return out;
}

static void unhexTo(const std::string& h, uint8_t* out) {
  for (size_t i = 0; i + 1 < h.size(); i += 2) out[i / 2] = static_cast<uint8_t>(std::stoul(h.substr(i, 2), nullptr, 16));
}

// ---- candidate images ---------------------------------------------------------------

static const char kVer[] = "0.5.0-qual.1", kBuild[] = "fe1b2c3";
static const std::string kRec = std::string("NGFWID2|") + kVer + "|" + kBuild +
                                "|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|";

struct ImgOpt {
  std::string rec = kRec;
  bool rec2 = false;      // a second NGFWID2 record
  bool noRec = false;
  bool unterminated = false;
  uint32_t seg1Addr = 0x40080000u;
  uint32_t seg1Len = 5000;
  uint32_t seg0Addr = 0x3F400020u;
  uint8_t magic = 0xE9;
  bool noDesc = false;
  size_t trailing = 0;
};

static void put32(Bytes& b, size_t at, uint32_t v) {
  for (int i = 0; i < 4; ++i) b[at + i] = static_cast<uint8_t>(v >> (8 * i));
}

static Bytes image(const ImgOpt& o = ImgOpt()) {
  Bytes b(24, 0);
  b[0] = o.magic;
  b[1] = 2;
  b[2] = 2;
  b[3] = 0x20;
  put32(b, 4, 0x40080400u);
  b[8] = 0xEE;
  b[23] = 1;  // hash_appended
  // segment 0: DROM, app descriptor + identity record(s)
  Bytes s0(512, 0);
  if (!o.noDesc) put32(s0, 0, 0xABCD5432u);
  if (!o.noRec) {
    std::memcpy(&s0[48], o.rec.data(), o.rec.size());
    if (o.unterminated) std::memset(&s0[48 + o.rec.size()], 'x', 512 - 48 - o.rec.size());
  }
  if (o.rec2) std::memcpy(&s0[320], o.rec.data(), o.rec.size());
  Bytes s1((o.seg1Len + 3) & ~3u);
  for (size_t i = 0; i < s1.size(); ++i) s1[i] = static_cast<uint8_t>((i * 7 + 3) & 0xFF);
  uint8_t checksum = 0xEF;
  const Bytes* segs[2] = {&s0, &s1};
  const uint32_t addrs[2] = {o.seg0Addr, o.seg1Addr};
  for (int k = 0; k < 2; ++k) {
    const size_t at = b.size();
    b.resize(at + 8);
    put32(b, at, addrs[k]);
    put32(b, at + 4, static_cast<uint32_t>(segs[k]->size()));
    b.insert(b.end(), segs[k]->begin(), segs[k]->end());
    for (uint8_t c : *segs[k]) checksum ^= c;
  }
  const size_t end = (b.size() + 1 + 15) & ~static_cast<size_t>(15);
  b.resize(end, 0);
  b[end - 1] = checksum;
  OtaProtocol::Sha256 h;
  h.update(b.data(), b.size());
  uint8_t d[32];
  h.finish(d);
  b.insert(b.end(), d, d + 32);
  b.insert(b.end(), o.trailing, 0xAB);
  return b;
}

// ---- store -------------------------------------------------------------------------

enum class Fault { None, FailNoEffect, TornFail };

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
  std::vector<Fault> plan;
  int writes = 0;
  virtual ~FakeStore() {}
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = keyIndex(key);
    if (i < 0 || !present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = keyIndex(key);
    if (i < 0 || len != kRecordSize) return false;
    const Fault f = plan.empty() ? Fault::None : plan.front();
    if (!plan.empty()) plan.erase(plan.begin());
    ++writes;
    switch (f) {
      case Fault::None:
        present[i] = true;
        val[i] = Bytes(buf, buf + len);
        return true;
      case Fault::FailNoEffect: return false;
      case Fault::TornFail:
        present[i] = true;
        val[i] = Bytes(kRecordSize, 0x5A);
        return false;
    }
    return false;
  }
};

static const uint32_t kRunLen = 1055952;
static const int kRunSeed = 3, kGenSeed = 1, kGen2Seed = 5;
static const uint32_t kOrd = 3;

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  if (encode(r, b.data()) != Check::Ok) setupFail("encode failed");
  return b;
}

static Record baseR(uint32_t seq) {
  Record r;
  std::memset(&r, 0, sizeof r);
  r.record_seq = seq;
  pat(r.assoc_generation, kGenSeed);
  r.assoc_ordinal = kOrd;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, kRunSeed);
  r.last_running_len = kRunLen;
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
  return r;
}

// ---- session, wire -------------------------------------------------------------------

static Session session(uint32_t ordinal = kOrd, int genSeed = kGenSeed, uint32_t conn = 2) {
  Session s;
  std::memset(&s, 0, sizeof s);
  s.conn.node_id[0] = 0x3c;
  s.conn.node_id[1] = 0x71;
  s.conn.node_id[2] = 0xbf;
  pat(s.conn.boot_id, 50);
  s.conn.conn_seq = conn;
  pat(s.conn.session_nonce, 51);
  s.grant.applied = true;
  std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
  s.grant.conn_seq = conn;
  std::memcpy(s.grant.session_nonce, s.conn.session_nonce, 16);
  s.grant.grant_rev = 12;
  s.grant.registration = Registration::Active;
  s.grant.authority = Authority::Ok;
  pat(s.grant.generation, genSeed);
  s.grant.ordinal = ordinal;
  s.grant.ota_v = 1;
  return s;
}

static const char kSelf[] = "3c71bf";
static std::unique_ptr<Parsed> gParsed(new Parsed());

static const Parsed& cmd(const std::string& msg) {
  const uint8_t* data = reinterpret_cast<const uint8_t*>(msg.data());
  const OtaInbound::Decision d = OtaInbound::route("nodegarden/3c71bf/cmd", data, msg.size(), kSelf);
  if (d.route != OtaInbound::Route::V1) setupFail("not routed V1: " + msg);
  OtaInbound::parseV1(d, data, msg.size(), kSelf, *gParsed);
  return *gParsed;
}

static std::string build(OtaProtocol::MessageBuilder& b) {
  char out[1024];
  const size_t n = b.write(out, sizeof out);
  if (n == 0) setupFail("builder");
  return std::string(out, n);
}

static const uint32_t kOpSeq = 5;
static const char kUrlHost[] = "http://hub.local:8000";

static std::string otaMsg(const std::string& art, uint32_t size, const char* ver = kVer, const char* bh = kBuild) {
  uint8_t c8[8], gen[16];
  pat(c8, 60);
  pat(gen, kGenSeed);
  const std::string c = "cmd_" + hexOf(c8, 8), g = "gen_" + hexOf(gen, 16);
  const OtaProtocol::OtaBinding fb = {c.c_str(), g.c_str(), kOpSeq, art.c_str(), size, ver, bh, "esp32"};
  char fp[65];
  OtaProtocol::fingerprint(fb, fp);
  const std::string url = std::string(kUrlHost) + "/api/ota/artifacts/" + art + ".bin";
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota");
  b.addUint("ota_v", 1);
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("op_seq", kOpSeq);
  b.addString("artifact_sha256", art.c_str());
  b.addUint("size", size);
  b.addString("url", url.c_str());
  b.addString("target_version", ver);
  b.addString("target_build_hash", bh);
  b.addString("firmware_target", "esp32");
  b.addString("fingerprint", fp);
  return build(b);
}

static std::string authorizeMsg(const Record& r, uint32_t start_s = 60, uint32_t install_s = 780) {
  OtaProtocol::MessageBuilder b;
  const std::string nonce = hexOf(r.admission_nonce, 16), boot = hexOf(r.admit_boot_id, 16),
                    sn = hexOf(r.session_nonce, 16), c = "cmd_" + hexOf(r.command_id, 8),
                    g = "gen_" + hexOf(r.txn_generation, 16), fp = hexOf(r.fingerprint, 32);
  b.addString("cmd", "ota_authorize");
  b.addUint("ota_v", 1);
  b.addString("decision", "authorized");
  b.addString("admission_nonce", nonce.c_str());
  b.addString("boot_id", boot.c_str());
  b.addString("session_nonce", sn.c_str());
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("op_seq", r.op_seq);
  b.addString("fingerprint", fp.c_str());
  b.addString("admission_id", "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7");
  b.addUint("start_within_s", start_s);
  b.addUint("install_within_s", install_s);
  return build(b);
}

static std::string receiptMsg(const Record& r, int slot) {
  const std::string d = hexOf(r.slots[slot].payload_sha256, 32), c = "cmd_" + hexOf(r.command_id, 8),
                    g = "gen_" + hexOf(r.txn_generation, 16);
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota_receipt");
  b.addUint("ota_v", 1);
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("event_seq", static_cast<uint32_t>(slot + 1));
  b.addString("payload_sha256", d.c_str());
  b.addString("disposition", "applied");
  b.addBool("final", true);
  return build(b);
}

static std::string field(const std::string& msg, const char* path) {
  Parsed p;
  if (OtaProtocol::parse(OtaProtocol::Channel::Status, msg.data(), msg.size(), p) != OtaProtocol::Error::None)
    return "?";
  const char* s;
  size_t len;
  uint64_t v;
  if (p.getString(path, s, len)) return std::string(s, len);
  if (p.getUint(path, v)) return std::to_string(v);
  return "";
}

static bool parsesAs(const std::string& m, OtaProtocol::Kind k) {
  Parsed p;
  return !m.empty() && OtaProtocol::parse(OtaProtocol::Channel::Status, m.data(), m.size(), p) ==
                           OtaProtocol::Error::None && p.kind == k;
}

// ---- world -----------------------------------------------------------------------------

struct FakeRng : OtaCore::NonceSource {
  int draws = 0;
  virtual ~FakeRng() {}
  bool draw(uint8_t out[16]) override {
    ++draws;
    for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>(((70 + draws + i) % 255) + 1);
    return true;
  }
};

static OtaExec::Transfer& xfer() { return OtaExecEsp::transfer("esp32"); }

static const uint32_t kT01 = 1000, kT02 = 2000;

// The Core's clock (see the header comment): every Core call of a World is
// given g_coreNow, and the executor clock port reads it; a flash-read hook
// can move it inside a unit (acceptance F3).
static uint32_t g_coreNow = 0;
static uint32_t coreClock() { return g_coreNow; }

struct World {
  FakeStore st;
  FakeRng rng;
  std::unique_ptr<Core> core;
  Session s = session();
  NodeEvidence ev;
  Bytes img;
  std::string art;
  bool bindExec = true;
  uint32_t base = 0;  // added to kT01 / kT02 (clock-wrap cases)
  explicit World(const Bytes& image = ::image(), bool bind = true) : img(image), art(shaHex(image)), bindExec(bind) {
    IdfShim::reset();
    IdfShim::dev().http.body = img;
    // A loadable source image in ota_0 (placed, not programmed: the
    // program counters stay the executor's), so the bootloader model can
    // fall back to it.
    const Bytes src = ::image();
    std::copy(src.begin(), src.end(), IdfShim::dev().flash.begin() + 0x10000);
    st.present[0] = st.present[1] = true;
    st.val[0] = enc(baseR(1));
    st.val[1] = enc(baseR(2));
    restart();
  }
  // The running slot and its API state as the shim's otadata says (post-boot
  // rows read them); H(R): the fixed source stand-in in ota_0, the artifact's
  // identity when ota_1 holds it.
  void observe() {
    std::memset(&ev, 0, sizeof ev);
    const int running = IdfShim::dev().running;
    ev.running.slot = static_cast<uint8_t>(running);
    esp_ota_img_states_t api = ESP_OTA_IMG_UNDEFINED;
    const esp_err_t e = esp_ota_get_state_partition(IdfShim::part(1 + running), &api);
    ev.running.img_state = e == ESP_ERR_NOT_FOUND ? static_cast<uint8_t>(OtaCodes::kImgNoEntry)
                           : e != ESP_OK          ? static_cast<uint8_t>(OtaCodes::kImgError)
                           : api == ESP_OTA_IMG_VALID ? static_cast<uint8_t>(OtaCodes::kOtaValid)
                           : api == ESP_OTA_IMG_PENDING_VERIFY ? static_cast<uint8_t>(OtaCodes::kOtaPendingVerify)
                           : api == ESP_OTA_IMG_ABORTED ? static_cast<uint8_t>(OtaCodes::kOtaAborted)
                           : api == ESP_OTA_IMG_INVALID ? static_cast<uint8_t>(OtaCodes::kOtaInvalid)
                                                       : static_cast<uint8_t>(OtaCodes::kOtaNew);
    ev.running.identity_known = true;
    if (running == 1 && IdfShim::slot(1, static_cast<uint32_t>(img.size())) == img) {
      unhexTo(art, ev.running.sha256);
      ev.running.len = static_cast<uint32_t>(img.size());
    } else {
      pat(ev.running.sha256, kRunSeed);
      ev.running.len = kRunLen;
    }
    ev.otadata.read_ok = true;
    IdfShim::rawEntry(0, ev.otadata.entry[0]);
    IdfShim::rawEntry(1, ev.otadata.entry[1]);
    ev.platform.firmware_target = "esp32";
    ev.platform.inactive_slot_size = 0x140000;
    ev.platform.nvs_free_entries = 300;
    ev.platform.rng = Rng::RfBacked;
    ev.platform.executor = Executor::TestFake;
    ev.platform.fw_version = "0.4.0";
    ev.platform.fw_build_hash = "a937489";
  }
  void restart(int bootSeed = 50) {
    observe();
    core.reset(new Core(st, rng));
    if (bindExec) core->bindExecutor(&xfer(), coreClock);
    Step b;
    core->begin(&b);
    uint8_t id[16];
    pat(id, bootSeed);
    core->recoverEarly(ev.running, ev.otadata);  // as the owner: before MQTT
    core->setBoot(id, ev.running, ev.otadata);
    pat(s.conn.boot_id, bootSeed);
    std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
  }
  // A power cut or restart: the pinned bootloader's boot, then a new Core.
  void reboot(int bootSeed) {
    IdfShim::bootloaderBoot();
    restart(bootSeed);
  }
  const Record* rec() const { return selectedRecord(core->journal()); }
  uint8_t phase() const { return rec() != nullptr ? rec()->phase : 0xFF; }
  // T01 -> request sent -> T02.
  bool authorize(uint32_t start_s = 60, uint32_t install_s = 780) {
    observe();
    g_coreNow = base + kT01;
    const OtaCore::Outcome o = core->onOta(cmd(otaMsg(art, static_cast<uint32_t>(img.size()))), ev, s, base + kT01);
    if (o.intent != Intent::SendAdmissionRequest) return false;
    core->admissionRequestSent(base + kT01 + 1);
    g_coreNow = base + kT02;
    const Step t = core->onAuthorize(cmd(authorizeMsg(*rec(), start_s, install_s)), s, base + kT02);
    return t.effect == StepEffect::Written && phase() == OtaCodes::kPhaseAuthorized;
  }
  // One loop pass's execute() at Core time `now`.
  Step exec(uint32_t now) {
    g_coreNow = now;
    return core->execute(s, now);
  }
  // execute() until a row is written (or anything but None), at most n
  // calls, each a loop pass of 1 ms on the socket's clock.
  Step run(uint32_t now = kT02 + 10, int n = 100000) {
    Step st = {StepEffect::None, nullptr, nullptr};
    for (int i = 0; i < n; ++i) {
      st = exec(now);
      if (st.effect != StepEffect::None || core->halted()) break;
      delay(1);
    }
    return st;
  }
  std::string event(int slot) {
    char buf[OtaJournal::kEventCap];
    Parsed p;
    const size_t n = core->eventBytes(slot, buf, sizeof buf, p);
    return std::string(buf, n);
  }
  // The running partition and otadata are only ever written by set_boot.
  bool runningUntouched() const { return IdfShim::dev().programmed[1 + IdfShim::dev().running] == 0; }
};

static bool reloadSelects(FakeStore& st, uint8_t phase) {
  std::unique_ptr<Journal> j(new Journal());
  loadJournal(st, j.get());
  const Record* r = selectedRecord(*j);
  return r != nullptr && r->phase == phase;
}

// The T05 the run produced: phase, reason, bytes field ("" when omitted).
static void expectFailed(World& w, const std::string& id, const char* phase, const char* reason,
                         const std::string& bytes) {
  check(w.phase() == OtaCodes::kPhaseDoneFailed, id, "DONE_FAILED");
  const std::string e = w.event(2);
  check(parsesAs(e, OtaProtocol::Kind::Failed), id + "-ev", "slot 3 is a valid failed event");
  check(field(e, "phase") == phase, id + "-phase", std::string("phase ") + phase + " got " + field(e, "phase"));
  check(field(e, "reason") == reason, id + "-reason", std::string("reason ") + reason + " got " + field(e, "reason"));
  check(field(e, "bytes") == bytes, id + "-bytes", "bytes '" + bytes + "' got '" + field(e, "bytes") + "'");
  check(IdfShim::dev().set_boots == 0, id + "-noswitch", "no set_boot");
  check(!IdfShim::dev().handle_open, id + "-closed", "no esp_ota handle left open");
  check(IdfShim::dev().http.live == 0, id + "-http", "no HTTP client left open");
  check(w.runningUntouched(), id + "-run", "running partition never programmed");
  check(IdfShim::dev().otadata_writes == 0, id + "-otadata", "otadata untouched");
  check(reloadSelects(w.st, OtaCodes::kPhaseDoneFailed), id + "-durable", "a reload selects DONE_FAILED");
  check(!w.core->activationRestartDue(w.s, 999999999), id + "-norestart", "a failure does not restart");
}

// ---- tests --------------------------------------------------------------------------------

static void testHappyPath(int chunk, const char* id) {
  World w;
  IdfShim::dev().http.max_chunk = chunk;
  check(w.authorize(), id, "T01, T02 durable");
  check(IdfShim::dev().begins == 0 && IdfShim::dev().http.opens == 0, std::string(id) + "-order",
        "nothing erased or fetched before execute() (T02 durable first)");
  const int writesBefore = w.st.writes;
  Step t = w.run();
  check(t.effect == StepEffect::Written && std::string(t.row) == "T04", std::string(id) + "-t04", "T04 written");
  check(w.phase() == OtaCodes::kPhaseVerified && reloadSelects(w.st, OtaCodes::kPhaseVerified),
        std::string(id) + "-verified", "VERIFIED durable");
  check(w.st.writes == writesBefore + 1, std::string(id) + "-onewrite", "download+verify wrote one record");
  check(IdfShim::dev().set_boots == 0, std::string(id) + "-nosel", "no set_boot in the T04 call");
  const std::string req = IdfShim::dev().http.request;
  check(req.compare(0, std::string::npos, "GET /api/ota/artifacts/" + w.art + ".bin HTTP/1.1\r\nHost: hub.local:8000\r\n"
                                              "Accept-Encoding: identity\r\nConnection: close\r\n\r\n") == 0 &&
            IdfShim::dev().http.host == "hub.local" && IdfShim::dev().http.port == 8000,
        std::string(id) + "-url", "one plain GET of the admitting ota's URL (no Range)");
  check(IdfShim::dev().http.opens == 1, std::string(id) + "-once", "one connection");
  check(IdfShim::slot(1, static_cast<uint32_t>(w.img.size())) == w.img, std::string(id) + "-bytes",
        "ota_1 holds exactly the artifact");
  t = w.run();
  check(t.effect == StepEffect::Written && std::string(t.row) == "T06", std::string(id) + "-t06", "T06 written");
  check(w.phase() == OtaCodes::kPhaseSelected && reloadSelects(w.st, OtaCodes::kPhaseSelected),
        std::string(id) + "-selected", "SELECTED durable");
  uint8_t e1[32];
  IdfShim::rawEntry(1, e1);
  const OtadataEntry d = decodeOtadataEntry(e1);
  check(d.intact && d.seq == 2 && d.state == OtaCodes::kOtaNew, std::string(id) + "-otadata",
        "sector 1 = {2, NEW} (B-5 prediction)");
  const std::string inst = w.event(1);
  check(parsesAs(inst, OtaProtocol::Kind::Installed), std::string(id) + "-inst", "slot 2 is a valid installed");
  check(field(inst, "slot") == "ota_1" && field(inst, "app_sha256") == w.art &&
            field(inst, "image_len") == std::to_string(w.img.size()) && field(inst, "fw_version") == kVer &&
            field(inst, "fw_build_hash") == kBuild && field(inst, "boot_id") == hexOf(w.rec()->admit_boot_id, 16),
        std::string(id) + "-instf", "installed = the bound identity, admitting boot, destination slot");
  check(w.runningUntouched(), std::string(id) + "-run", "running partition never programmed");
  check(IdfShim::dev().otadata_writes == 1, std::string(id) + "-ow", "otadata written once (set_boot)");
  check(!w.core->activationRestartDue(w.s, kT02 + 20), std::string(id) + "-wait", "waits for the receipt");
  check(w.core->activationRestartDue(w.s, kT02 + 10 + 10000), std::string(id) + "-10s", "restart after 10 s");
  // The receipt: final for slot 2 ends the wait at once.
  const OtaCore::Receipt r = w.core->onReceipt(cmd(receiptMsg(*w.rec(), 1)), w.s);
  check(r.kind == OtaCore::Receipt::Final && r.slot == 1, std::string(id) + "-rcpt", "slot 2 final receipt");
  w.s.receipts.final_mask = 2;
  std::memcpy(w.s.receipts.command_id, w.rec()->command_id, 8);
  check(w.core->activationRestartDue(w.s, kT02 + 20), std::string(id) + "-rnow", "restart on the final receipt");
  const int sw = IdfShim::dev().set_boots;
  w.run(kT02 + 30, 50);
  check(IdfShim::dev().set_boots == sw && w.phase() == OtaCodes::kPhaseSelected, std::string(id) + "-idle",
        "nothing runs after the activation boundary");
}

static void testDigestSizeImage() {
  {  // served bytes differ from the bound SHA-256 (same size): D1
    World w;
    Bytes other = w.img;
    other[600] ^= 0x40;
    IdfShim::dev().http.body = other;
    check(w.authorize(), "WD-1", "authorized");
    check(w.run().effect == StepEffect::Written, "WD-2", "T05 written");
    expectFailed(w, "WD", "verify", "checksum_mismatch", std::to_string(w.img.size()));
    check(IdfShim::dev().ends == 0 && IdfShim::dev().aborts == 1, "WD-3", "aborted before esp_ota_end");
  }
  {  // Content-Length other than the bound size
    World w;
    IdfShim::dev().http.content_length = static_cast<long>(w.img.size()) + 16;
    check(w.authorize() && w.run().effect == StepEffect::Written, "WS-1", "T05");
    expectFailed(w, "WS", "download", "http_error", "0");
    check(IdfShim::dev().begins == 1 && IdfShim::dev().aborts == 1, "WS-2", "begun, then aborted");
  }
  {  // a redirect is not followed
    World w;
    IdfShim::dev().http.status = 302;
    IdfShim::dev().http.extra_headers = "location: http://elsewhere/x.bin\r\n";
    check(w.authorize() && w.run().effect == StepEffect::Written, "WR-1", "T05");
    expectFailed(w, "WR", "download", "http_error", "0");
    check(IdfShim::dev().http.opens == 1, "WR-2", "no second request");
  }
  {  // not an image (bound by its own digest): esp_ota_write refuses the first byte
    ImgOpt o;
    o.magic = 0x7F;
    World w(image(o));
    check(w.authorize() && w.run().effect == StepEffect::Written, "WM-1", "T05");
    expectFailed(w, "WM", "download", "write_failed", "");
  }
  struct Case {
    const char* id;
    ImgOpt o;
    const char* reason;
  };
  ImgOpt nonLoaded, trailing, noRec, two, dv0, noOta1, badLabel, unterm, badTarget, iramLoader, notDrom;
  nonLoaded.seg1Addr = 0x00001000u;
  trailing.trailing = 16;
  noRec.noRec = true;
  two.rec2 = true;
  dv0.rec = std::string("NGFWID2|") + kVer + "|" + kBuild + "|target=esp32|session=1|ota=1|jr=1|jw=1|dv=0|";
  noOta1.rec = std::string("NGFWID2|") + kVer + "|" + kBuild + "|target=esp32|session=1|ota=2|jr=1|jw=1|dv=1|";
  badLabel.rec = std::string("NGFWID2|0.5.1|") + kBuild + "|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|";
  unterm.unterminated = true;
  badTarget.rec = std::string("NGFWID2|") + kVer + "|" + kBuild + "|target=esp32s3|session=1|ota=1|jr=1|jw=1|dv=1|";
  iramLoader.seg1Addr = 0x40078000u;
  notDrom.seg0Addr = 0x400D0020u;
  const Case cases[] = {
      {"D4-nonloaded", nonLoaded, "noncanonical_image"},
      {"D4-trailing", trailing, "noncanonical_image"},
      {"D4-loader", iramLoader, "noncanonical_image"},
      {"D4-notdrom", notDrom, "noncanonical_image"},
      {"D5-none", noRec, "target_label_mismatch"},
      {"D5-two", two, "target_label_mismatch"},
      {"D5-label", badLabel, "target_label_mismatch"},
      {"D5-unterminated", unterm, "target_label_mismatch"},
      {"D5-target", badTarget, "target_label_mismatch"},
      {"D6-dv0", dv0, "incompatible_target_protocol"},
      {"D6-ota", noOta1, "incompatible_target_protocol"},
  };
  for (const Case& c : cases) {
    World w(image(c.o));
    check(w.authorize(), std::string(c.id) + "-a", "authorized");
    check(w.run().effect == StepEffect::Written, std::string(c.id) + "-w", "T05 written");
    expectFailed(w, c.id, "verify", c.reason, std::to_string(w.img.size()));
    check(IdfShim::dev().ends == 1, std::string(c.id) + "-end", "the verdict comes after esp_ota_end (D2)");
  }
}

static void testTransport() {
  {  // network drop mid-download: exact bytes
    World w;
    IdfShim::dev().http.drop_at = 3000;
    check(w.authorize() && w.run().effect == StepEffect::Written, "ND-1", "T05");
    expectFailed(w, "ND", "download", "http_error", "3000");
  }
  {  // the body ends early
    World w;
    IdfShim::dev().http.eof_at = 2048;
    IdfShim::dev().http.max_chunk = 300;
    check(w.authorize() && w.run().effect == StepEffect::Written, "SB-1", "T05");
    expectFailed(w, "SB", "download", "short_body", "2048");
  }
  struct HeadCase {
    const char* id;
    const char* extra;
    const char* raw;
    long length;  // -2: correct
  };
  const HeadCase heads[] = {
      {"HH-chunked", "transfer-encoding: chunked\r\n", "", -2},
      {"HH-gzip", "Content-Encoding: gzip\r\n", "", -2},
      {"HH-twolen", "Content-Length: 5600\r\n", "", -2},
      {"HH-nolen", "", "", -1},
      {"HH-badlen", "", "", 99},
      {"HH-proto", "", "HTTP/9.1 200 OK\r\ncontent-length: 5600\r\n\r\n", -2},
      {"HH-garbage", "", "hello\r\n\r\n", -2},
      {"HH-huge", "", "", -2},
  };
  for (const HeadCase& c : heads) {
    World w;
    IdfShim::Http& h = IdfShim::dev().http;
    h.extra_headers = c.extra;
    h.raw_head = c.raw;
    h.content_length = c.length;
    if (std::string(c.id) == "HH-huge") h.extra_headers = "x-pad: " + std::string(1100, 'a') + "\r\n";
    if (std::string(c.id) == "HH-twolen") h.extra_headers = "Content-Length: " + std::to_string(w.img.size()) + "\r\n";
    check(w.authorize() && w.run().effect == StepEffect::Written, std::string(c.id) + "-1", "T05");
    expectFailed(w, c.id, "download", "http_error", "0");
  }
  {  // accepted variants: HTTP/1.0, mixed-case headers, the head and body in one read
    World w;
    IdfShim::dev().http.raw_head = "HTTP/1.0 200 OK\r\nCONTENT-LENGTH:  " + std::to_string(w.img.size()) +
                                   " \r\nServer: uvicorn\r\n\r\n";
    check(w.authorize() && w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "HV-1",
          "a valid response head in another spelling is accepted");
  }
  {  // the URL parser (the codec already bounds the URL; this is the socket's view)
    OtaHttp::Url u;
    check(OtaHttp::parseUrl("http://192.168.1.10:8000/api/x.bin", &u) && std::string(u.host) == "192.168.1.10" &&
              u.port == 8000 && std::string(u.path) == "/api/x.bin",
          "UR-1", "host, port, path");
    check(OtaHttp::parseUrl("http://hub/a", &u) && u.port == 80, "UR-2", "default port 80");
    const char* bad[] = {"https://hub/a", "http://hub", "http://:80/a", "http://hub:0/a", "http://hub:70000/a",
                         "http://Hub/a", "http://hub/a b", "http://user@hub/a", "ftp://hub/a"};
    for (const char* b : bad) check(!OtaHttp::parseUrl(b, &u), std::string("UR-bad ") + b, "refused");
  }
  {  // a write fails: the exact count is unknown, bytes omitted
    World w;
    IdfShim::dev().write_fail_at = 2500;
    check(w.authorize() && w.run().effect == StepEffect::Written, "WF-1", "T05");
    expectFailed(w, "WF", "download", "write_failed", "");
  }
  {  // esp_ota_begin fails
    World w;
    IdfShim::dev().begin_fail = true;
    check(w.authorize() && w.run().effect == StepEffect::Written, "BF-1", "T05");
    expectFailed(w, "BF", "download", "write_failed", "0");
    check(IdfShim::dev().http.opens == 0, "BF-2", "nothing fetched");
  }
  {  // the running slot is the recorded destination: never begun
    World w;
    check(w.authorize(), "RS-1", "authorized");
    IdfShim::dev().running = 1;
    check(w.run().effect == StepEffect::Written, "RS-2", "T05");
    check(IdfShim::dev().begins == 0, "RS-3", "esp_ota_begin never called on the running slot");
    expectFailed(w, "RS", "download", "write_failed", "0");
  }
  {  // HTTP open fails
    World w;
    IdfShim::dev().http.open_fail = true;
    check(w.authorize() && w.run().effect == StepEffect::Written, "HO-1", "T05");
    expectFailed(w, "HO", "download", "http_error", "0");
  }
  {  // D2 fails
    World w;
    IdfShim::dev().end_fail = true;
    check(w.authorize() && w.run().effect == StepEffect::Written, "EF-1", "T05");
    expectFailed(w, "EF", "verify", "image_invalid", std::to_string(w.img.size()));
  }
  {  // D3: the readback differs from what was streamed
    World w;
    IdfShim::dev().corrupt_after_end = true;
    check(w.authorize() && w.run().effect == StepEffect::Written, "RB-1", "T05");
    expectFailed(w, "RB", "verify", "readback_mismatch", std::to_string(w.img.size()));
  }
  {  // D3: a readback read fails
    World w;
    IdfShim::dev().read_fail_at = 4096;
    check(w.authorize() && w.run().effect == StepEffect::Written, "RF-1", "T05");
    expectFailed(w, "RF", "verify", "readback_mismatch", std::to_string(w.img.size()));
  }
}

static void testTimers() {
  {  // start_within_s: esp_ota_begin not started in time
    World w;
    check(w.authorize(5, 780), "TS-1", "authorized");
    check(w.run(kT02 + 5000, 1).effect == StepEffect::Written, "TS-2", "T05 at start_within_s");
    expectFailed(w, "TS", "download", "install_timeout", "0");
    check(IdfShim::dev().begins == 0, "TS-3", "never begun");
  }
  {  // install_within_s elapses mid-download: exact bytes
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(60, 30), "TI-1", "authorized");
    for (int i = 0; i < 4; ++i) w.exec(kT02 + 10);  // begin + 3 blocks
    check(w.run(kT02 + 30000, 1).effect == StepEffect::Written, "TI-2", "T05 at install_within_s");
    expectFailed(w, "TI", "download", "install_timeout", std::to_string(IdfShim::dev().pos));
    check(IdfShim::dev().pos > 0 && IdfShim::dev().pos < w.img.size(), "TI-pos", "stopped mid-download");
  }
  {  // install_within_s elapses before the switch (the last guard)
    World w;
    check(w.authorize(60, 30), "TG-1", "authorized");
    check(w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "TG-2", "T04");
    check(w.run(kT02 + 30000, 1).effect == StepEffect::Written, "TG-3", "T05 at the last guard");
    expectFailed(w, "TG", "switch", "install_timeout", std::to_string(w.img.size()));
  }
}

static void testOtadataAndSwitch() {
  {  // otadata changed between T01 and T04
    World w;
    check(w.authorize(), "OC-1", "authorized");
    IdfShim::setEntry(1, 9, 2);
    IdfShim::dev().otadata_writes = 0;
    IdfShim::dev().programmed[0] = 0;
    check(w.run().effect == StepEffect::Written, "OC-2", "T05");
    expectFailed(w, "OC", "verify", "otadata_changed", std::to_string(w.img.size()));
  }
  struct Case {
    const char* id;
    IdfShim::SetBoot mode;
    bool updated;  // sector 1 holds an older entry (NOSEL possible)
    uint8_t phase;
    const char* row;
    uint8_t unres;
    int actSlot;  // -1: restart at once
  };
  const Case cases[] = {
      {"SW-first-error", IdfShim::SetBoot::ErrorNoWrite, false, OtaCodes::kPhaseUnresolved, "T07",
       OtaCodes::kUnresSwitchAmbiguous, -1},
      {"SW-nosel", IdfShim::SetBoot::ErrorNoWrite, true, OtaCodes::kPhaseDoneFailed, "T07", 0, 2},
      {"SW-lost-ok", IdfShim::SetBoot::OkNoWrite, true, OtaCodes::kPhaseDoneFailed, "T07", 0, 2},
      {"SW-after", IdfShim::SetBoot::ErrorAfterWrite, false, OtaCodes::kPhaseSelected, "T07", 0, 1},
      {"SW-erase", IdfShim::SetBoot::EraseOnly, true, OtaCodes::kPhaseUnresolved, "T07",
       OtaCodes::kUnresSwitchAmbiguous, -1},
      {"SW-foreign", IdfShim::SetBoot::ForeignSeq, false, OtaCodes::kPhaseUnresolved, "T07",
       OtaCodes::kUnresForeignOtadata, -1},
      {"SW-updated-ok", IdfShim::SetBoot::Normal, true, OtaCodes::kPhaseSelected, "T06", 0, 1},
  };
  for (const Case& c : cases) {
    const std::string id = c.id;
    World w;
    if (c.updated) {
      // After an earlier update: sector 0 {3, VALID} (ota_0 runs), sector 1
      // {2, VALID} (older); pred_seq 4 for ota_1, so NOSEL exists (§9.2).
      IdfShim::setEntry(0, 3, 2);
      IdfShim::setEntry(1, 2, 2);
      IdfShim::dev().otadata_writes = 0;
      IdfShim::dev().programmed[0] = 0;
    }
    IdfShim::dev().set_boot = c.mode;
    check(w.authorize(), id + "-a", "authorized");
    check(w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, id + "-t04", "T04");
    const Step t = w.run();
    check(t.effect == StepEffect::Written && t.row != nullptr && std::string(t.row) == c.row, id + "-row",
          std::string("row ") + c.row + " got " + (t.row ? t.row : "null"));
    check(w.phase() == c.phase && reloadSelects(w.st, c.phase), id + "-phase", "durable phase");
    check(IdfShim::dev().set_boots == 1, id + "-once", "set_boot called exactly once");
    if (c.phase == OtaCodes::kPhaseUnresolved) {
      check(w.rec()->entry_phase == OtaCodes::kPhaseVerified && w.rec()->unres_reason == c.unres &&
                w.rec()->slots[0].kind == OtaCodes::kKindAccepted && w.rec()->slots[1].kind == OtaCodes::kKindEmpty &&
                w.rec()->slots[2].kind == OtaCodes::kKindEmpty,
            id + "-unres", "UNRESOLVED from VERIFIED, reason, E1 kept, no outcome event");
    }
    if (c.phase == OtaCodes::kPhaseDoneFailed) {
      const std::string e = w.event(2);
      check(field(e, "phase") == "switch" && field(e, "reason") == "switch_rejected" &&
                field(e, "bytes") == std::to_string(w.img.size()),
            id + "-ev", "failed / switch / switch_rejected / full size");
    }
    if (c.phase == OtaCodes::kPhaseSelected)
      check(parsesAs(w.event(1), OtaProtocol::Kind::Installed), id + "-inst", "installed");
    check(w.core->activationRestartDue(w.s, kT02 + 10) == (c.actSlot < 0), id + "-act0",
          "restart at once only without an event");
    check(w.core->activationRestartDue(w.s, kT02 + 10 + 10000), id + "-act10", "restart within 10 s");
    check(w.runningUntouched(), id + "-run", "running partition never programmed");
  }
  {  // the T06 write fails definitely after set_boot: restart, never retried
    World w;
    check(w.authorize() && w.run().effect == StepEffect::Written, "T6F-1", "T04");
    w.st.plan = {Fault::FailNoEffect};
    const Step t = w.run();
    check(t.effect == StepEffect::Restart && w.core->halted(), "T6F-2", "restart (recovery: R-P)");
    check(reloadSelects(w.st, OtaCodes::kPhaseVerified), "T6F-3", "the store still holds VERIFIED");
    w.reboot(52);  // the bootloader boots the selected destination, pending
    const int writes = w.st.writes;
    const Step r = w.core->service(w.s, 500);
    w.run(600, 20);
    check(r.effect == StepEffect::Written && std::string(r.row) == "R-P2" && w.st.writes == writes + 1 &&
              w.phase() == OtaCodes::kPhaseTrial && w.rec()->slots[1].kind == OtaCodes::kKindInstalled,
          "T6F-4", "an earlier boot's VERIFIED with SEL(pending) and D-ok: R-P2 TRIAL, slot 2 created");
    check(IdfShim::dev().set_boots == 1, "T6F-5", "set_boot is never repeated");
  }
}

static void testJournalFaults() {
  {  // T04 DEFINITE: no set_boot; T05 journal_write_failed when writable
    World w;
    check(w.authorize(), "J4-1", "authorized");
    w.st.plan = {Fault::FailNoEffect};
    const Step t = w.run();
    check(t.effect == StepEffect::NotWritten && w.phase() == OtaCodes::kPhaseAuthorized, "J4-2", "T04 not written");
    check(w.run(kT02 + 20, 1).effect == StepEffect::None, "J4-3", "retry waits");
    check(w.run(kT02 + 10 + 15000, 1).effect == StepEffect::Written, "J4-4", "T05 after the retry wait");
    expectFailed(w, "J4", "verify", "journal_write_failed", std::to_string(w.img.size()));
  }
  {  // T04 torn: UNCERTAIN -> restart -> R-D1
    World w;
    check(w.authorize(), "JT-1", "authorized");
    w.st.plan = {Fault::TornFail};
    check(w.run().effect == StepEffect::Restart && w.core->halted(), "JT-2", "restart");
    check(IdfShim::dev().set_boots == 0 && !IdfShim::dev().handle_open, "JT-3", "no set_boot, nothing open");
    w.restart(53);
    check(w.core->journal().sel.state == State::Selected &&
              selectedRecord(w.core->journal())->phase == OtaCodes::kPhaseUnresolved,
          "JT-4", "R-D1: the survivor wrapped UNRESOLVED");
  }
  {  // T05 DEFINITE: retried with the same reason and bytes
    World w;
    IdfShim::dev().http.drop_at = 2000;
    check(w.authorize(), "J5-1", "authorized");
    w.st.plan = {Fault::FailNoEffect};
    check(w.run().effect == StepEffect::NotWritten && w.phase() == OtaCodes::kPhaseAuthorized, "J5-2", "T05 not written");
    IdfShim::dev().http.drop_at = -1;
    check(w.run(kT02 + 10 + 15000, 1).effect == StepEffect::Written, "J5-3", "retried");
    expectFailed(w, "J5", "download", "http_error", "2000");
  }
}

static void testPowerCuts() {
  {  // mid-download: R-A2, bytes unknown; nothing selected
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "PC-1", "authorized");
    for (int i = 0; i < 3; ++i) w.exec(kT02 + 10);
    w.restart(54);
    const Step st = w.core->service(w.s, 100);
    check(st.effect == StepEffect::Written && std::string(st.row) == "R-A2", "PC-2", "R-A2");
    const std::string e = w.event(2);
    check(field(e, "phase") == "download" && field(e, "reason") == "interrupted" && field(e, "bytes") == "",
          "PC-3", "failed / download / interrupted / bytes omitted");
    check(IdfShim::dev().set_boots == 0 && w.runningUntouched(), "PC-4", "nothing selected");
  }
  {  // a cut after T04 (VERIFIED, no set_boot) and after T06 (SELECTED): the post-boot rows
    for (int cut = 0; cut < 2; ++cut) {
      World w;
      const std::string id = cut == 0 ? "PV" : "PS";
      check(w.authorize() && w.run().effect == StepEffect::Written, id + "-1", "T04");
      if (cut == 1) check(w.run().effect == StepEffect::Written, id + "-2", "T06");
      w.reboot(55);
      const int writes = w.st.writes;
      w.core->service(w.s, 100);
      w.run(200, 20);
      // VERIFIED, sector 1 still blank (first USB install): AMBIG, never
      // NOSEL -> R-V1 (written before MQTT). SELECTED: the destination booted
      // pending -> R-P2 TRIAL.
      if (cut == 0)
        check(w.st.writes == writes && w.phase() == OtaCodes::kPhaseUnresolved &&
                  w.rec()->unres_reason == OtaCodes::kUnresSwitchAmbiguous && IdfShim::dev().running == 0,
              id + "-3", "R-V1 UNRESOLVED switch_ambiguous at boot (pre-MQTT), the source runs");
      else
        check(w.st.writes == writes + 1 && w.phase() == OtaCodes::kPhaseTrial && IdfShim::dev().running == 1,
              id + "-3", "R-P2 TRIAL in the candidate's boot");
      // A new ota is refused: a transaction exists.
      w.observe();
      const OtaCore::Outcome o = w.core->onOta(cmd(otaMsg(w.art, static_cast<uint32_t>(w.img.size()))), w.ev, w.s, 300);
      check(o.intent == Intent::Replay || o.intent == Intent::Reject || o.intent == Intent::None, id + "-4",
            "no second admission");
      // A newer generation: UNRESOLVED holds it in RAM (§5.4: the next
      // baseline carries it); TRIAL writes the association only.
      Session g = session(kOrd + 1, kGen2Seed);
      std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
      std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
      const Step t = w.core->onGrant(g, w.ev.running, 400);
      if (cut == 0)
        check(t.effect == StepEffect::None && std::string(t.why) == "ram_only" &&
                  w.phase() == OtaCodes::kPhaseUnresolved,
              id + "-5", "UNRESOLVED: adoption held in RAM, nothing written");
      else
        check(t.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseTrial &&
                  w.rec()->assoc_ordinal == kOrd + 1 && w.rec()->slots[2].kind == OtaCodes::kKindEmpty,
              id + "-5", "TRIAL: association only, outcome untouched");
      check(w.core->counters().inconsistent == 0, id + "-6", "nothing counted inconsistent");
    }
  }
}

static void testGeneration() {
  struct Case {
    const char* id;
    int units;  // execute() calls before the grant (0: not begun)
    const char* phase;
    bool verified;  // the grant comes after T04 (VERIFIED, unswitched)
  };
  const Case cases[] = {{"GN-0", 0, "download", false},
                        {"GN-dl", 3, "download", false},
                        {"GN-vf", 8, "verify", false},  // begin, 6 blocks (5600 B), 1 readback chunk
                        {"GN-sw", 0, "switch", true}};
  for (const Case& c : cases) {
    const std::string id = c.id;
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), id + "-a", "authorized");
    std::string bytes = "0";
    if (c.verified) {
      check(w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, id + "-t04", "T04");
      bytes = std::to_string(w.img.size());
    } else {
      for (int i = 0; i < c.units; ++i) w.exec(kT02 + 10);
      if (c.units == 3) bytes = std::to_string(IdfShim::dev().pos);  // exactly what was programmed
      if (c.units == 8) bytes = std::to_string(w.img.size());
    }
    Session g = session(kOrd + 1, kGen2Seed);
    std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
    std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
    const Step t = w.core->onGrant(g, w.ev.running, kT02 + 20);
    check(t.effect == StepEffect::Written && std::string(t.why) == "adopted", id + "-t16", "T16 adopted");
    check(w.rec()->assoc_ordinal == kOrd + 1, id + "-assoc", "association adopted in the same write");
    const std::string e = w.event(2);
    check(field(e, "reason") == "generation_replaced" && field(e, "phase") == c.phase && field(e, "bytes") == bytes,
          id + "-ev", std::string("generation_replaced / ") + c.phase + " / " + bytes + " got " + field(e, "phase") +
                          "/" + field(e, "bytes"));
    check(field(e, "node_generation") == "gen_" + hexOf(w.rec()->txn_generation, 16), id + "-gen",
          "the event keeps the transaction's generation");
    check(!IdfShim::dev().handle_open && IdfShim::dev().http.live == 0, id + "-stop", "transfer stopped");
    w.s = g;
    w.run(kT02 + 30, 50);
    check(IdfShim::dev().set_boots == 0 && w.phase() == OtaCodes::kPhaseDoneFailed, id + "-end",
          "no set_boot after the generation change");
  }
  {  // T16 adoption DEFINITE: the executor stops itself (T05 generation_replaced)
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "GH-1", "authorized");
    for (int i = 0; i < 3; ++i) w.exec(kT02 + 10);
    Session g = session(kOrd + 1, kGen2Seed);
    std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
    std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onGrant(g, w.ev.running, kT02 + 20).effect == StepEffect::NotWritten, "GH-2", "T16 not written");
    w.s = g;
    check(w.run(kT02 + 20 + 15000, 1).effect == StepEffect::Written, "GH-3", "T05 after the retry wait");
    const std::string e = w.event(2);
    check(field(e, "reason") == "generation_replaced" && field(e, "bytes") == std::to_string(IdfShim::dev().pos) &&
              IdfShim::dev().pos > 0,
          "GH-4",
          "T05 generation_replaced with the exact bytes");
  }
  {  // a fence or quarantine after admission does not revoke the execution (§6.5)
    World w;
    check(w.authorize(), "GF-1", "authorized");
    w.s.grant.authority = Authority::Quarantined;
    check(w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "GF-2",
          "a committed admission continues under a quarantined session");
  }
}

static void testDuplicatesAndGates() {
  {  // a duplicate ota during the download: replay, no second begin, no write
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "DU-1", "authorized");
    w.exec(kT02 + 10);
    w.exec(kT02 + 10);
    const int writes = w.st.writes;
    w.observe();
    const OtaCore::Outcome o = w.core->onOta(cmd(otaMsg(w.art, static_cast<uint32_t>(w.img.size()))), w.ev, w.s, kT02 + 11);
    check(o.intent == Intent::Replay && w.st.writes == writes, "DU-2", "replay, no write");
    // A late duplicate authorization is ignored.
    const Step a = w.core->onAuthorize(cmd(authorizeMsg(*w.rec())), w.s, kT02 + 12);
    check(a.effect == StepEffect::None && w.st.writes == writes, "DU-3", "ignored");
    check(w.run().effect == StepEffect::Written && IdfShim::dev().begins == 1, "DU-4", "one begin, T04");
  }
  {  // progress: stateless, valid, rate-limited per connection
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "PG-1", "authorized");
    check(!w.core->progressDue(w.s, kT02 + 10), "PG-2", "not before the transfer started");
    w.exec(kT02 + 10);
    w.exec(kT02 + 10);
    check(w.core->progressDue(w.s, kT02 + 10), "PG-3", "due once started");
    char buf[256];
    Parsed p;
    const size_t n = w.core->progress(buf, sizeof buf, p);
    const std::string m(buf, n);
    check(parsesAs(m, OtaProtocol::Kind::Progress) && field(m, "bytes") == std::to_string(IdfShim::dev().pos) &&
              IdfShim::dev().pos > 0 &&
              field(m, "total") == std::to_string(w.img.size()),
          "PG-4", "progress bytes / total");
    w.core->progressSent(w.s, kT02 + 10);
    check(!w.core->progressDue(w.s, kT02 + 5000), "PG-5", "rate-limited");
    check(w.core->progressDue(w.s, kT02 + 10 + 10000), "PG-6", "after 10 s");
    Session other = w.s;
    other.conn.conn_seq = 3;
    other.grant.conn_seq = 3;
    check(w.core->progressDue(other, kT02 + 20), "PG-7", "a new connection starts afresh");
  }
  {  // executor value Absent (production): every ota refused; the adapter is never called
    World w;
    w.observe();
    w.ev.platform.executor = Executor::Absent;
    const OtaCore::Outcome o = w.core->onOta(cmd(otaMsg(w.art, static_cast<uint32_t>(w.img.size()))), w.ev, w.s, kT01);
    check(o.intent == Intent::Reject && std::string(o.reason) == "executor_absent", "PA-1", "executor_absent");
    w.run(kT02, 100);
    check(IdfShim::dev().begins == 0 && IdfShim::dev().http.opens == 0 && IdfShim::dev().set_boots == 0 &&
              w.st.writes == 0,
          "PA-2", "no write, no erase, no fetch, no switch");
  }
  {  // no executor bound: the accepted admission-boundary T05 (nothing written)
    World w(image(), false);
    check(w.authorize(), "NB-1", "authorized");
    check(w.run(kT02 + 10, 5).effect == StepEffect::None, "NB-2", "execute() does nothing unbound");
    const Step t = w.core->service(w.s, kT02 + 60000);
    check(t.effect == StepEffect::Written && std::string(t.row) == "T05", "NB-3", "T05 install_timeout");
    check(field(w.event(2), "bytes") == "0" && IdfShim::dev().begins == 0, "NB-4", "bytes 0, never begun");
  }
}

// ---- direct unit checks (classifier, builders, Transfer over fakes) ------------------------

static void putEntry(uint8_t out[32], uint32_t seq, uint32_t state) {
  std::memset(out, 0xFF, 32);
  for (int i = 0; i < 4; ++i) {
    out[i] = static_cast<uint8_t>(seq >> (8 * i));
    out[24 + i] = static_cast<uint8_t>(state >> (8 * i));
    out[28 + i] = static_cast<uint8_t>(IdfShim::seqCrc(seq) >> (8 * i));
  }
}

// A record whose snapshot is sector 0 = {s0, st0}, sector 1 = {s1, st1}
// (raw IDF states), predicted sector 1 with pred_seq.
static Record snapRecord(uint32_t s0, uint8_t c0, uint32_t s1, uint8_t c1, uint32_t pred) {
  Record r;
  std::memset(&r, 0, sizeof r);
  r.snap_seq0 = s0;
  r.snap_state0 = c0;
  r.snap_seq1 = s1;
  r.snap_state1 = c1;
  r.snap_flags = static_cast<uint8_t>(kSnapIntact0 | kSnapIntact1 | kSnapPredSector);
  r.pred_seq = pred;
  return r;
}

static void testClassifier() {
  using OtaSwitch::Class;
  // After an update: sector 0 {3, VALID} active, sector 1 {2, VALID}; ota_1: pred 4.
  const Record r = snapRecord(3, OtaCodes::kOtaValid, 2, OtaCodes::kOtaValid, 4);
  struct Case {
    const char* id;
    uint32_t s1, st1;  // present sector 1 (raw state; seq 0xFFFFFFFF: blank)
    uint32_t s0;       // present sector 0 seq (state VALID)
    Class cls;
    bool selNew;
  };
  const Case cases[] = {
      {"CL-nosel", 2, 2, 3, Class::NoSel, false},
      {"CL-sel-new", 4, 0, 3, Class::Sel, true},
      {"CL-sel-valid", 4, 2, 3, Class::Sel, false},  // a selection, but not NEW: never T06
      {"CL-blank", 0xFFFFFFFFu, 0xFFFFFFFFu, 3, Class::Ambig, false},
      {"CL-foreign-seq", 9, 0, 3, Class::Foreign, false},
      {"CL-foreign-state", 2, 4, 3, Class::Foreign, false},  // p VALID cannot become ABORTED by itself
      {"CL-other-sector", 2, 2, 5, Class::Foreign, false},
  };
  for (const Case& c : cases) {
    OtadataEvidence e;
    e.read_ok = true;
    putEntry(e.entry[0], c.s0, 2);
    if (c.s1 == 0xFFFFFFFFu) std::memset(e.entry[1], 0xFF, 32);
    else putEntry(e.entry[1], c.s1, c.st1);
    const OtaSwitch::Verdict v = OtaSwitch::classify(r, e);
    check(v.cls == c.cls && OtaSwitch::selectedNew(v) == c.selNew, c.id,
          std::string("class ") + OtaSwitch::className(v.cls));
  }
  {  // p pending_verify: the bootloader's ABORTED rewrite is no selection (N(p))
    const Record pv = snapRecord(3, OtaCodes::kOtaValid, 2, OtaCodes::kOtaPendingVerify, 4);
    OtadataEvidence e;
    e.read_ok = true;
    putEntry(e.entry[0], 3, 2);
    putEntry(e.entry[1], 2, 4);
    check(OtaSwitch::classify(pv, e).cls == Class::NoSel, "CL-np-aborted", "pending_verify -> aborted is in N(p)");
  }
  {  // sequence reuse after a rollback: {1 VALID, 2 ABORTED}, ota_1 -> pred 2 = p.seq
    const Record ru = snapRecord(1, OtaCodes::kOtaValid, 2, OtaCodes::kOtaAborted, 2);
    OtadataEvidence e;
    e.read_ok = true;
    putEntry(e.entry[0], 1, 2);
    putEntry(e.entry[1], 2, 4);
    check(OtaSwitch::classify(ru, e).cls == Class::Ambig, "CL-reuse", "the restored snapshot is AMBIG, never NOSEL");
    putEntry(e.entry[1], 2, 0);
    check(OtaSwitch::selectedNew(OtaSwitch::classify(ru, e)), "CL-reuse-sel", "{2, NEW}: SEL");
    check(OtaSwitch::snapshotMatches(ru, e) == false, "CL-snap-1", "sector 1 differs: no T04");
    putEntry(e.entry[1], 2, 4);
    check(OtaSwitch::snapshotMatches(ru, e), "CL-snap-2", "both sectors equal: T04 allowed");
    e.read_ok = false;
    check(OtaSwitch::classify(ru, e).cls == Class::Unread && !OtaSwitch::snapshotMatches(ru, e), "CL-unread",
          "unread: no witness, no T04");
  }
}

static void testBuilders() {
  // A journal holding one selected record in `phase` (built through the codec).
  struct J {
    std::unique_ptr<Journal> j{new Journal()};
    explicit J(uint8_t phase) {
      FakeStore st;
      Record r = baseR(2);
      r.phase = phase;
      pat(r.txn_generation, kGenSeed);
      r.txn_ordinal = kOrd;
      pat(r.command_id, 60);
      r.op_seq = 4;
      pat(r.fingerprint, 61);
      pat(r.admission_nonce, 62);
      pat(r.session_nonce, 63);
      pat(r.admit_boot_id, 64);
      pat(r.artifact_sha256, 65);
      r.artifact_size = 5600;
      std::memcpy(r.target_version, "0.5.0", 5);
      std::memcpy(r.target_build_hash, "fe1b2c3", 7);
      r.source_slot.subtype = OtaCodes::kSubtypeOta0;
      r.source_slot.offset = kOta0Offset;
      r.dest_slot.subtype = OtaCodes::kSubtypeOta1;
      r.dest_slot.offset = kOta1Offset;
      pat(r.source_sha256, kRunSeed);
      r.source_len = kRunLen;
      std::memcpy(r.source_version, "0.4.0", 5);
      std::memcpy(r.source_build_hash, "a937489", 7);
      r.snap_seq0 = 1;
      r.snap_state0 = OtaCodes::kOtaValid;
      r.snap_flags = static_cast<uint8_t>(kSnapIntact0 | kSnapBlank1 | kSnapPredSector);
      r.pred_seq = 2;
      r.hw_op_seq = 4;
      if (phase >= OtaCodes::kPhaseAuthorized) {
        pat(r.admission_id, 66);
        r.slots[0].kind = OtaCodes::kKindAccepted;
        std::memcpy(r.slots[0].event_boot_id, r.admit_boot_id, 16);
      }
      st.present[0] = st.present[1] = true;
      st.val[0] = enc(r);
      st.val[1] = enc(baseR(1));
      loadJournal(st, j.get());
      if (selectedRecord(*j) == nullptr) setupFail("builder fixture not selected");
    }
  };
  std::unique_ptr<Built> b(new Built());
  char text[OtaJournal::kEventCap];
  Parsed p;
  uint8_t boot[16];
  pat(boot, 50);
  uint8_t g[16];
  pat(g, kGen2Seed);
  {
    J v(OtaCodes::kPhaseVerified);
    ExecProgress prog = {OtaCodes::kFailedVerify, true, 5600, false};
    Fence f;
    check(buildAssociation(*v.j, g, kOrd + 1, 1, boot, &prog, text, p, b.get(), &f) == TxnError::Phase, "BU-1",
          "VERIFIED without unswitched: refused (whether set_boot ran is unknown)");
    prog.unswitched = true;
    check(buildAssociation(*v.j, g, kOrd + 1, 1, boot, &prog, text, p, b.get(), &f) == TxnError::None &&
              b->rec.phase == OtaCodes::kPhaseDoneFailed && b->rec.slots[2].aux8 == OtaCodes::kFailedSwitch &&
              b->rec.slots[2].aux32 == 5600,
          "BU-2", "unswitched VERIFIED: DONE_FAILED / switch / full size");
    check(buildFailed(*v.j, OtaCodes::kFailedSwitch, OtaCodes::kReasonSwitchRejected, true, 100, boot, text, p,
                      b.get()) == TxnError::Phase,
          "BU-3", "switch bytes must be the full size");
    check(buildFailed(*v.j, OtaCodes::kFailedVerify, OtaCodes::kReasonInstallTimeout, true, 5600, boot, text, p,
                      b.get()) == TxnError::Phase,
          "BU-4", "VERIFIED leaves only with phase switch");
  }
  {
    J a(OtaCodes::kPhaseAuthorized);
    check(buildFailed(*a.j, OtaCodes::kFailedSwitch, OtaCodes::kReasonInstallTimeout, true, 5600, boot, text, p,
                      b.get()) == TxnError::Phase,
          "BU-5", "AUTHORIZED never leaves with phase switch");
    check(buildFailed(*a.j, OtaCodes::kFailedVerify, OtaCodes::kReasonChecksumMismatch, true, 10, boot, text, p,
                      b.get()) == TxnError::Phase,
          "BU-6", "verify bytes must be the full size");
    check(buildFailed(*a.j, OtaCodes::kFailedDownload, OtaCodes::kReasonHttpError, true, 6000, boot, text, p,
                      b.get()) == TxnError::Phase,
          "BU-7", "bytes never exceed the artifact size");
    check(buildSelected(*a.j, text, p, b.get()) == TxnError::Phase && buildUnresolved(*a.j, 0, b.get()) ==
              TxnError::Event,
          "BU-8", "SELECTED only from VERIFIED; an UNRESOLVED needs a reason");
  }
}

struct FakeFlash : OtaExec::Flash {
  uint8_t running = 1;
  int begins = 0;
  virtual ~FakeFlash() {}
  bool begin(const PartSlot&, uint32_t) override { return ++begins > 0; }
  bool write(const uint8_t*, size_t) override { return true; }
  bool end() override { return true; }
  void abort() override {}
  bool read(uint32_t, uint8_t*, size_t) override { return false; }
  bool setBoot() override { return false; }
  void otadata(OtadataEvidence* o) override { std::memset(o, 0, sizeof *o); }
  uint8_t runningSlot() override { return running; }
};

struct GreedyDownload : OtaExec::Download {
  size_t max_cap = 0;
  virtual ~GreedyDownload() {}
  bool open(const char*, uint32_t) override { return true; }
  int read(uint8_t* buf, size_t cap) override {  // always fills whatever it is offered
    if (cap > max_cap) max_cap = cap;
    std::memset(buf, 0xE9, cap);
    return static_cast<int>(cap);
  }
  void close() override {}
};

static void testTransferPorts() {
  FakeFlash fl;
  GreedyDownload dl;
  std::unique_ptr<OtaExec::Transfer> t(new OtaExec::Transfer(dl, fl, "esp32"));
  Record r;
  std::memset(&r, 0, sizeof r);
  r.phase = OtaCodes::kPhaseAuthorized;
  pat(r.command_id, 9);
  r.artifact_size = 1500;
  r.dest_slot.subtype = OtaCodes::kSubtypeOta1;
  r.dest_slot.offset = kOta1Offset;
  t->arm(r.command_id, "http://h/a", 10);
  check(!t->start(r) && fl.begins == 0 && t->failure().reason == OtaCodes::kReasonWriteFailed, "TP-1",
        "the running slot is never begun (Transfer's own check)");
  fl.running = 0;
  check(t->start(r) && fl.begins == 1, "TP-2", "the inactive slot is begun");
  t->step(r);
  t->step(r);
  check(t->bytes() == 1500 && dl.max_cap == 1024, "TP-3", "never asks for more than kBlock or past `size`");
  check(t->status() == OtaExec::Status::Failed && t->failure().reason == OtaCodes::kReasonChecksumMismatch, "TP-4",
        "exactly size bytes, then D1");
  uint8_t other[8];
  pat(other, 10);
  check(!t->armedFor(other) && t->armedFor(r.command_id), "TP-5", "the URL belongs to its command only");
}

static void testServiceAndEarlierBoot() {
  {  // service() never ends a running transfer of this boot (the executor owns it)
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(60, 780), "SV-1", "authorized");
    w.exec(kT02 + 10);
    w.exec(kT02 + 10);
    const int writes = w.st.writes;
    w.core->service(w.s, kT02 + 70000);  // past start_within_s: begun in time
    check(w.st.writes == writes && w.phase() == OtaCodes::kPhaseAuthorized, "SV-2", "no T05 from service()");
    check(w.run(kT02 + 70000).effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "SV-3",
          "the transfer completes");
  }
  {  // the last guard: a newer generation whose T16 failed between T04 and the switch
    World w;
    check(w.authorize() && w.run().effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "LG-1",
          "T04");
    Session g = session(kOrd + 1, kGen2Seed);
    std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
    std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onGrant(g, w.ev.running, kT02 + 20).effect == StepEffect::NotWritten, "LG-2", "T16 not written");
    w.s = g;
    check(w.run(kT02 + 20 + 15000, 1).effect == StepEffect::Written, "LG-3", "the switch call writes T05");
    expectFailed(w, "LG", "switch", "generation_replaced", std::to_string(w.img.size()));
  }
  {  // D7: the running slot became the destination during the transfer
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "D7-1", "authorized");
    w.exec(kT02 + 10);  // begun on ota_1 while ota_0 runs
    IdfShim::dev().running = 1;
    check(w.run().effect == StepEffect::Written, "D7-2", "T05");
    const std::string e = w.event(2);
    check(field(e, "phase") == "verify" && field(e, "reason") == "image_invalid", "D7-3", "D7: image_invalid");
  }
  {  // AUTHORIZED of an earlier boot (R-A2 not yet written): T16 bytes omitted
    World w;
    IdfShim::dev().http.max_chunk = 1024;
    check(w.authorize(), "EB-1", "authorized");
    for (int i = 0; i < 3; ++i) w.exec(kT02 + 10);
    w.restart(57);
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->service(w.s, 100).effect == StepEffect::NotWritten, "EB-2", "R-A2 not written");
    Session g = session(kOrd + 1, kGen2Seed);
    std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
    std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
    check(w.core->onGrant(g, w.ev.running, 200).effect == StepEffect::Written, "EB-3", "T16 adopted");
    const std::string e = w.event(2);
    check(field(e, "reason") == "generation_replaced" && field(e, "phase") == "download" && field(e, "bytes") == "",
          "EB-4", "an earlier boot's position is unknown: bytes omitted");
  }
}

// ---- candidate checker unit tests and the shipped image --------------------------------

static OtaImage::Policy verdict(const Bytes& b, size_t chunk = 333, OtaImage::Fwid2* id = nullptr, bool* ok = nullptr) {
  static OtaImage::CandidateCheck c;
  c.reset(static_cast<uint32_t>(b.size()));
  for (size_t at = 0; at < b.size(); at += chunk) c.feed(b.data() + at, std::min(chunk, b.size() - at));
  if (id != nullptr) *ok = c.identity(id);
  return c.policy();
}

static void testCandidate(const char* releaseBin) {
  OtaImage::Fwid2 id;
  bool ok = false;
  for (size_t chunk : {1, 7, 1024, 100000}) {
    check(verdict(image(), chunk, &id, &ok) == OtaImage::Policy::Ok && ok &&
              std::string(id.version) == kVer && std::string(id.target) == "esp32" && OtaImage::compatibleV1(id),
          "CC-ok-" + std::to_string(chunk), "valid at any chunking, record parsed");
  }
  Bytes b = image();
  b[b.size() - 1] ^= 1;
  check(verdict(b) == OtaImage::Policy::Digest, "CC-digest", "appended digest");
  b = image();
  b[b.size() - 33] ^= 1;
  check(verdict(b) == OtaImage::Policy::Checksum, "CC-checksum", "checksum byte");
  b = image();
  b.resize(b.size() - 5);
  check(verdict(b) == OtaImage::Policy::Truncated, "CC-trunc", "truncated");
  ImgOpt o;
  o.noDesc = true;
  check(verdict(image(o)) == OtaImage::Policy::NoAppDesc, "CC-desc", "no app descriptor");
  o = ImgOpt();
  o.seg1Len = 6;
  b = image(o);
  check(verdict(b) == OtaImage::Policy::Ok, "CC-len4", "lengths rounded to 4 by the builder");
  b = image();
  b[1] = 0;
  check(verdict(b) == OtaImage::Policy::Segments, "CC-segs", "no segments");
  b = image();
  b[12] = 9;
  check(verdict(b) == OtaImage::Policy::Chip, "CC-chip", "chip id");
  b = image();
  b[23] = 0;
  check(verdict(b) == OtaImage::Policy::NoHash, "CC-hash", "hash_appended");
  o = ImgOpt();
  o.seg0Addr = 0x3F400040u;  // DROM, misaligned with its offset
  check(verdict(image(o)) == OtaImage::Policy::MmuAlignment, "CC-mmu", "MMU page alignment");
  o = ImgOpt();
  o.seg1Addr = 0x00001000u;
  check(verdict(image(o)) == OtaImage::Policy::NonLoaded, "CC-nonloaded", "a non-loaded segment, named");
  o = ImgOpt();
  o.seg1Addr = 0x3FFF0000u;  // bootloader data
  check(verdict(image(o)) == OtaImage::Policy::LoadAddress, "CC-boot", "overlaps bootloader DRAM");
  ImgOpt legacy;
  legacy.rec = std::string("NGFWID1|") + kVer + "|" + kBuild + "|";
  check(verdict(image(legacy), 1024, &id, &ok) == OtaImage::Policy::Ok && !ok, "CC-legacy",
        "a canonical NGFWID1-only image has no NGFWID2 identity (D5)");
  const char* bad[] = {
      "NGFWID2|0.5|x|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1",          // no closing '|'
      "NGFWID2|0.5|x|target=esp32|session=01|ota=1|jr=1|jw=1|dv=1|",        // leading zero
      "NGFWID2|0.5|x|target=esp32|session=2,1|ota=1|jr=1|jw=1|dv=1|",       // not ascending
      "NGFWID2|0.5|x|target=esp32|session=1,2,3,4,5|ota=1|jr=1|jw=1|dv=1|", // five values
      "NGFWID2|0.5|x|target=esp32|session=256|ota=1|jr=1|jw=1|dv=1|",       // > 255
      "NGFWID2|0.5|x|target=ESP32|session=1|ota=1|jr=1|jw=1|dv=1|",         // target pattern
      "NGFWID2|-0.5|x|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|",        // label start
      "NGFWID2|0.5|x|target=esp32|ota=1|session=1|jr=1|jw=1|dv=1|",         // order
      "NGFWID2|0.5|x|target=esp32|session=1|ota=1|jr=1|jw=1|dv=2|",         // dv
      "NGFWID2|0.5|x|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|extra|",   // extra field
  };
  for (const char* r : bad) {
    ImgOpt q;
    q.rec = r;
    verdict(image(q), 64, &id, &ok);
    check(!ok, std::string("CC-rec ") + r, "malformed record refused");
  }
  ImgOpt q;
  q.rec = "NGFWID2|0.5|x|target=esp32|session=1,2|ota=1,9|jr=1|jw=1|dv=1|";
  verdict(image(q), 64, &id, &ok);
  check(ok && OtaImage::compatibleV1(id) && id.high, "CC-sets", "multi-value sets accepted, 1 contained");
  if (releaseBin != nullptr) {
    FILE* f = std::fopen(releaseBin, "rb");
    Bytes rel;
    if (f != nullptr) {
      uint8_t buf[4096];
      size_t n;
      while ((n = std::fread(buf, 1, sizeof buf, f)) > 0) rel.insert(rel.end(), buf, buf + n);
      std::fclose(f);
    }
    check(verdict(rel, 1024, &id, &ok) == OtaImage::Policy::Ok, "CC-release",
          "the shipped release image passes the D4 policy (fwimage.py accepts it)");
    check(ok && std::string(id.target) == "esp32" && id.dv == 1 && OtaImage::compatibleV1(id), "CC-release-v1",
          "the shipped release has one valid ESP32 NGFWID2 identity with dv=1 and supports v1 (D5/D6)");
  }
}

static Bytes readFile(const char* path) {
  Bytes out;
  FILE* f = std::fopen(path, "rb");
  if (f == nullptr) return out;
  uint8_t buf[4096];
  size_t n;
  while ((n = std::fread(buf, 1, sizeof buf, f)) > 0) out.insert(out.end(), buf, buf + n);
  std::fclose(f);
  return out;
}

// Images built from this tree (argv[2..], e.g. the offline Xtensa release and
// qualification links) carry v1 protocol sets. Their build role determines dv.
static void testBuiltImages(int argc, char** argv) {
  for (int i = 2; i < argc; ++i) {
    const Bytes b = readFile(argv[i]);
    OtaImage::Fwid2 id;
    bool ok = false;
    const std::string tag = std::string("BI ") + argv[i];
    check(!b.empty() && verdict(b, 1024, &id, &ok) == OtaImage::Policy::Ok, tag + " D4", "policy ok, L = size");
    check(ok && std::string(id.target) == "esp32" && OtaImage::compatibleV1(id) == (id.dv == 1), tag + " D5/D6",
          "one valid ESP32 NGFWID2 identity, v1 compatible exactly when dv=1");
  }
}

// ---- acceptance F1: bounded, cooperative acquisition (OtaHttp::Get alone) ----------------

// A timed peer: the clock moves only between read() calls (loop passes);
// every socket operation inside one read() is counted.
struct TimedSock : OtaHttp::Socket {
  std::string response, request;
  size_t at = 0;
  uint32_t now = 0, t_start = 0, next = 0;
  uint32_t resolve_ms = 0, connect_ms = 0, send_ms = 0;
  bool resolve_never = false, refuse = false, start_fail = false;
  size_t send_max = 0, frag = 0;
  uint32_t gap = 0;  // > 0: one byte per gap from gap_from on
  size_t gap_from = 0;
  long close_at = -1;      // the peer closes after this many response bytes
  bool keep_open = false;  // all sent: stall open instead of closing
  bool started = false;
  int ops = 0, starts = 0, stops = 0;
  virtual ~TimedSock() {}
  bool start(const char*, uint16_t) override {
    ++ops;
    ++starts;
    started = true;
    t_start = now;
    return !start_fail;
  }
  int ready() override {
    ++ops;
    const uint32_t t = now - t_start;
    if (resolve_never || t < resolve_ms) return 0;
    if (t < resolve_ms + connect_ms) return 0;
    return refuse ? -1 : 1;
  }
  int put(const uint8_t* d, size_t n) override {
    ++ops;
    if (now - t_start < resolve_ms + connect_ms + send_ms) return 0;
    const size_t k = send_max > 0 && send_max < n ? send_max : n;
    request.append(reinterpret_cast<const char*>(d), k);
    return static_cast<int>(k);
  }
  int get(uint8_t* b, size_t cap) override {
    ++ops;
    if (request.find("\r\n\r\n") == std::string::npos) return OtaHttp::kNone;
    const size_t limit = close_at >= 0 && static_cast<size_t>(close_at) < response.size()
                             ? static_cast<size_t>(close_at) : response.size();
    if (at >= limit) return close_at >= 0 || !keep_open ? OtaHttp::kPeerClosed : OtaHttp::kNone;
    const bool gapped = gap > 0 && at >= gap_from;
    if (gapped && static_cast<int32_t>(now - next) < 0) return OtaHttp::kNone;
    size_t n = std::min(cap, limit - at);
    if (gap > 0 && at < gap_from) n = std::min(n, gap_from - at);
    if (gapped) n = 1;
    if (frag > 0) n = std::min(n, frag);
    std::memcpy(b, response.data() + at, n);
    at += n;
    if (gapped) next = now + gap;
    return static_cast<int>(n);
  }
  void stop() override {
    ++stops;
    started = false;
  }
  uint32_t nowMs() override { return now; }
};

struct GetRun {
  int result;  // 1: the whole body; else the failing read() value
  uint32_t elapsed;
  std::string body;
  int max_ops;
  long calls;
};

static const char* const kUrl = "http://hub.local:8000/api/ota/artifacts/x.bin";

static std::string respond(const std::string& body, const std::string& extra = "") {
  return "HTTP/1.1 200 OK\r\nContent-Length: " + std::to_string(body.size()) + "\r\n" + extra + "\r\n" + body;
}

// Loop passes of `step` ms until the body is complete or read() fails.
static GetRun drive(TimedSock& s, uint32_t len, uint32_t step = 1, long max_calls = 5000000) {
  OtaHttp::Get g(s);
  GetRun r = {0, 0, "", 0, 0};
  const uint32_t t0 = s.now;
  if (!g.open(kUrl, len)) {
    r.result = -99;
    return r;
  }
  check(s.ops == 0, "GT-open", "open() does no socket operation");
  for (r.calls = 0; r.calls < max_calls; ++r.calls) {
    s.ops = 0;
    uint8_t buf[1024];
    const size_t want = std::min<size_t>(sizeof buf, len - r.body.size());
    const int n = g.read(buf, want);
    if (s.ops > r.max_ops) r.max_ops = s.ops;
    if (n > 0) r.body.append(reinterpret_cast<const char*>(buf), static_cast<size_t>(n));
    if (r.body.size() == len) {
      r.result = 1;
      break;
    }
    if (n < 0) {
      r.result = n;
      break;
    }
    s.now += step;
  }
  r.elapsed = s.now - t0;
  g.close();
  return r;
}

static void testHttpTiming() {
  const std::string body = "0123456789";
  {  // the independent review's probe: a valid 217-byte head, one byte per 4,999 ms
    TimedSock s;
    s.response = "HTTP/1.1 200 OK\r\nContent-Length: 1\r\nX-Pad: " + std::string(170, 'a') + "\r\n\r\nZ";
    s.gap = 4999;
    s.next = 4999;  // the first byte after one gap, as in the probe
    const GetRun r = drive(s, 1);
    check(r.result == OtaExec::kReadFailed && r.elapsed == OtaHttp::kAcquireMs, "GT-1",
          "the dribbled head fails at the absolute acquisition deadline (elapsed " + std::to_string(r.elapsed) + ")");
    check(s.at < 5 && s.stops == 1 && !s.started, "GT-1b", "a few bytes arrived; the socket is stopped");
    check(r.max_ops <= 4, "GT-1c", "at most one operation per stage in any read()");
  }
  {  // fragmented head, fast: one byte per get
    for (size_t frag = 1; frag <= 40; ++frag) {
      TimedSock s;
      s.response = respond(body, "Server: x\r\n");
      s.frag = frag;
      const GetRun r = drive(s, static_cast<uint32_t>(body.size()));
      check(r.result == 1 && r.body == body, "GT-2/" + std::to_string(frag), "fragmented response accepted");
      check(r.max_ops <= 5, "GT-2ops/" + std::to_string(frag), "bounded operations per read()");
    }
  }
  {  // name resolution, connect and send delays inside the deadline
    TimedSock s;
    s.response = respond(body);
    s.resolve_ms = 3000;
    s.connect_ms = 3000;
    s.send_ms = 2000;
    s.send_max = 7;
    const GetRun r = drive(s, static_cast<uint32_t>(body.size()));
    check(r.result == 1 && r.body == body && r.elapsed >= 8000 && r.elapsed < OtaHttp::kAcquireMs, "GT-3",
          "slow DNS + connect + send, then the response: accepted");
    check(s.request == "GET /api/ota/artifacts/x.bin HTTP/1.1\r\nHost: hub.local:8000\r\n"
                       "Accept-Encoding: identity\r\nConnection: close\r\n\r\n",
          "GT-3req", "the request survives partial sends intact");
  }
  {  // each stage alone never ends: the same deadline
    const char* ids[] = {"GT-dns", "GT-connect", "GT-send", "GT-head"};
    for (int k = 0; k < 4; ++k) {
      TimedSock s;
      s.response = respond(body);
      if (k == 0) s.resolve_never = true;
      if (k == 1) s.connect_ms = 60000;
      if (k == 2) s.send_ms = 60000;
      if (k == 3) {
        s.close_at = -1;
        s.response = "HTTP/1.1 200 OK\r\n";
        s.keep_open = true;
      }
      const GetRun r = drive(s, static_cast<uint32_t>(body.size()));
      check(r.result == OtaExec::kReadFailed && r.elapsed == OtaHttp::kAcquireMs && s.stops == 1, ids[k],
            "fails at the acquisition deadline (elapsed " + std::to_string(r.elapsed) + ")");
    }
  }
  {  // the deadline boundary: complete at t0 + 9,999 is in time, at t0 + 10,000 it is not
    TimedSock a;
    a.response = respond(body);
    a.resolve_ms = OtaHttp::kAcquireMs - 1;
    check(drive(a, static_cast<uint32_t>(body.size())).result == 1, "GT-edge1", "complete one ms before: accepted");
    TimedSock b;
    b.response = respond(body);
    b.resolve_ms = OtaHttp::kAcquireMs;
    const GetRun r = drive(b, static_cast<uint32_t>(body.size()));
    check(r.result == OtaExec::kReadFailed && r.elapsed == OtaHttp::kAcquireMs, "GT-edge2",
          "at the deadline itself: refused");
  }
  {  // the 32-bit clock wraps during acquisition
    TimedSock s;
    s.now = 0xFFFFF000u;
    s.response = "HTTP/1.1 200 OK\r\nContent-Length: 1\r\nX-Pad: " + std::string(170, 'a') + "\r\n\r\nZ";
    s.gap = 4999;
    s.next = s.now;
    const GetRun r = drive(s, 1);
    check(r.result == OtaExec::kReadFailed && r.elapsed == OtaHttp::kAcquireMs, "GT-wrap",
          "the deadline holds across the clock wrap");
    TimedSock q;
    q.now = 0xFFFFFFF0u;
    q.response = respond(body);
    q.resolve_ms = 5000;
    check(drive(q, static_cast<uint32_t>(body.size())).result == 1, "GT-wrap2", "and does not fire early");
  }
  {  // body: a stalled peer fails stall_ms after its last byte; a slow one does not
    TimedSock s;
    s.response = respond(body).substr(0, respond(body).size() - 7);  // 3 body bytes, then silence
    s.keep_open = true;
    const GetRun r = drive(s, static_cast<uint32_t>(body.size()));
    check(r.result == OtaExec::kReadFailed && r.body == "012" && r.elapsed == OtaHttp::kStallMs, "GT-stall",
          "body stall: refused stall_ms after the last byte (elapsed " + std::to_string(r.elapsed) + ")");
    TimedSock d;
    d.response = respond(body);
    d.gap = OtaHttp::kStallMs - 1;
    d.gap_from = d.response.size() - body.size();
    const GetRun q = drive(d, static_cast<uint32_t>(body.size()));
    check(q.result == 1 && q.body == body && q.elapsed > OtaHttp::kAcquireMs, "GT-slowbody",
          "a slow but moving body continues (bounded by install_within_s in the Core)");
  }
  {  // closes and refusals
    TimedSock a;
    a.response = respond(body);
    a.close_at = static_cast<long>(a.response.size()) - 4;
    const GetRun r = drive(a, static_cast<uint32_t>(body.size()));
    check(r.result == OtaExec::kReadClosed && r.body == "012345", "GT-close", "closed mid-body: kReadClosed");
    TimedSock b;
    b.response = respond(body);
    b.close_at = 10;
    check(drive(b, static_cast<uint32_t>(body.size())).result == OtaExec::kReadFailed, "GT-closehead",
          "closed inside the head: kReadFailed");
    TimedSock c;
    c.response = respond(body);
    c.refuse = true;
    check(drive(c, static_cast<uint32_t>(body.size())).result == OtaExec::kReadFailed && c.stops == 1, "GT-refused",
          "a refused connect fails and stops the socket");
    TimedSock d;
    d.start_fail = true;
    check(drive(d, 10).result == OtaExec::kReadFailed && d.stops == 1, "GT-startfail", "a refused start fails");
    TimedSock e;
    e.response = respond(body) + "EXCESS";
    const GetRun x = drive(e, static_cast<uint32_t>(body.size()));
    check(x.result == 1 && x.body == body, "GT-excess", "bytes beyond Content-Length are never handed out");
    TimedSock f;
    f.response = respond(body);
    check(drive(f, static_cast<uint32_t>(body.size()) + 1).result == OtaExec::kReadFailed, "GT-len",
          "Content-Length must equal the bound size");
  }
  {  // misuse: read before open / after close
    TimedSock s;
    OtaHttp::Get g(s);
    uint8_t b[4];
    check(g.read(b, 4) == OtaExec::kReadFailed && s.ops == 0, "GT-closed", "no open GET: kReadFailed, no I/O");
    check(!g.open("https://h/a", 4) && !g.open(kUrl, 0), "GT-badopen", "bad URL / zero size refused");
  }
}

// ---- acceptance F4: strict status / header grammar ----------------------------------------

static void testHttpGrammar() {
  struct Case {
    const char* id;
    const char* head;
    bool ok;
  };
  const Case cases[] = {
      {"HG-ok", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n", true},
      {"HG-ok10", "HTTP/1.0 200 OK\r\ncontent-length:4\r\n\r\n", true},
      {"HG-okows", "HTTP/1.1 200 OK\r\nCONTENT-LENGTH: \t4 \t\r\nServer: uvicorn\r\nX-Empty:\r\n\r\n", true},
      {"HG-okreason", "HTTP/1.1 200 \r\nContent-Length: 4\r\n\r\n", true},
      {"HG-okobs", "HTTP/1.1 200 Gut \xC3\xBC\r\nX-A: v\xE4l\r\nContent-Length: 4\r\n\r\n", true},
      {"HG-2000", "HTTP/1.1 2000 BAD\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-20", "HTTP/1.1 20 OK\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-noreasonsp", "HTTP/1.1 200\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-tab", "HTTP/1.1\t200 OK\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-lower", "http/1.1 200 OK\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-12", "HTTP/1.2 200 OK\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-201", "HTTP/1.1 201 Created\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-302", "HTTP/1.1 302 Found\r\nLocation: http://x/\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-ctlreason", "HTTP/1.1 200 O\x01K\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-lfstatus", "HTTP/1.1 200 OK\nContent-Length: 4\r\n\r\n", false},
      {"HG-lfheader", "HTTP/1.1 200 OK\r\nContent-Length: 4\nX: y\r\n\r\n", false},
      {"HG-lfend", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\n\r\n\r\n", false},
      {"HG-barecr", "HTTP/1.1 200 OK\r\nX: a\rb\r\nContent-Length: 4\r\n\r\n", false},
      // A bare CR that would otherwise split one line into two valid ones.
      {"HG-barecr2", "HTTP/1.1 200 OK\r\nX: a\rbY: c\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-barecr3", "HTTP/1.1 200 OK\r\nContent-Length: 4\rxX: y\r\n\r\n", false},
      {"HG-nocolon", "HTTP/1.1 200 OK\r\nNo-colon\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-fold-sp", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\n Transfer-Encoding: chunked\r\n\r\n", false},
      {"HG-fold-tab", "HTTP/1.1 200 OK\r\nX: a\r\n\tb\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-spcolon", "HTTP/1.1 200 OK\r\nTransfer-Encoding : chunked\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-emptyname", "HTTP/1.1 200 OK\r\n: x\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-spname", "HTTP/1.1 200 OK\r\nContent Length: 4\r\n\r\n", false},
      {"HG-te", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\ntransfer-encoding: identity\r\n\r\n", false},
      {"HG-te-case", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\nTRANSFER-ENCODING:\tchunked\r\n\r\n", false},
      {"HG-te-empty", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\nTransfer-Encoding:\r\n\r\n", false},
      {"HG-ce", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\nContent-Encoding: identity\r\n\r\n", false},
      {"HG-ce-gzip", "HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-cl-dup", "HTTP/1.1 200 OK\r\nContent-Length: 4\r\nContent-Length: 4\r\n\r\n", false},
      {"HG-cl-list", "HTTP/1.1 200 OK\r\nContent-Length: 4, 4\r\n\r\n", false},
      {"HG-cl-plus", "HTTP/1.1 200 OK\r\nContent-Length: +4\r\n\r\n", false},
      {"HG-cl-two", "HTTP/1.1 200 OK\r\nContent-Length: 4 4\r\n\r\n", false},
      {"HG-cl-empty", "HTTP/1.1 200 OK\r\nContent-Length:\r\n\r\n", false},
      {"HG-cl-big", "HTTP/1.1 200 OK\r\nContent-Length: 00000000004\r\n\r\n", false},
      {"HG-cl-none", "HTTP/1.1 200 OK\r\nServer: x\r\n\r\n", false},
      {"HG-cl-other", "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n", false},
      {"HG-noheaders", "HTTP/1.1 200 OK\r\n\r\n", false},
      {"HG-garbage", "hello\r\n\r\n", false},
  };
  for (const Case& c : cases) {
    const std::string h = c.head;
    int status = -1;
    const bool ok = OtaHttp::parseHead(reinterpret_cast<const uint8_t*>(h.data()), h.size(), 4, &status);
    check(ok == c.ok, c.id, c.ok ? "accepted" : "refused");
    // The same head through Get (fragmented at 3 bytes), then the body.
    TimedSock s;
    s.response = h + "ABCD";
    s.frag = 3;
    const GetRun r = drive(s, 4);
    check((r.result == 1) == c.ok && (!c.ok || r.body == "ABCD"), std::string(c.id) + "-get",
          c.ok ? "Get accepts it" : "Get refuses it, no body byte handed out");
    check(c.ok || r.body.empty(), std::string(c.id) + "-nobody", "a refused head hands out nothing");
  }
  {  // a NUL inside a field value
    static const char raw[] = "HTTP/1.1 200 OK\r\nX: a\0b\r\nContent-Length: 4\r\n\r\n";
    const std::string h(raw, sizeof raw - 1);
    int st = 0;
    check(!OtaHttp::parseHead(reinterpret_cast<const uint8_t*>(h.data()), h.size(), 4, &st), "HG-nul",
          "NUL refused");
  }
}

// ---- acceptance F1 through the real ESP32 adapter (lwIP shim) ------------------------------

static void testAdapterBounded() {
  {  // the dribbled head through the adapter: http_error after the acquisition deadline
    World w;
    IdfShim::dev().http.gap_ms = 4999;
    check(w.authorize(), "AB-1a", "authorized");
    const unsigned long t0 = millis();
    long passes = 0;
    Step st = {StepEffect::None, nullptr, nullptr};
    while (st.effect == StepEffect::None && passes < 100000) {
      st = w.exec(kT02 + 10);
      ++passes;
      delay(1);
    }
    const unsigned long dt = millis() - t0;
    check(st.effect == StepEffect::Written && dt >= OtaHttp::kAcquireMs && dt <= OtaHttp::kAcquireMs + 2, "AB-1",
          "T05 once the acquisition deadline passed (" + std::to_string(dt) + " ms, " + std::to_string(passes) +
              " loop passes, each returning)");
    expectFailed(w, "AB-1", "download", "http_error", "0");
    check(IdfShim::dev().http.blocking == 0 && IdfShim::dev().http.lookups == 1, "AB-1nb",
          "no call that could wait; one lookup");
  }
  {  // the Core regains control between units: a newer grant during the dribble
    World w;
    IdfShim::dev().http.gap_ms = 4999;
    check(w.authorize(), "AB-2a", "authorized");
    for (int i = 0; i < 3000; ++i) {
      w.exec(kT02 + 10);
      delay(1);
    }
    check(w.phase() == OtaCodes::kPhaseAuthorized && IdfShim::dev().http.live == 1, "AB-2b", "still acquiring");
    Session g = session(kOrd + 1, kGen2Seed);
    std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
    std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
    const Step t = w.core->onGrant(g, w.ev.running, kT02 + 20);
    check(t.effect == StepEffect::Written, "AB-2", "a grant between units is processed (T16)");
    const std::string e = w.event(2);
    check(field(e, "reason") == "generation_replaced" && field(e, "phase") == "download" && field(e, "bytes") == "0",
          "AB-2ev", "generation_replaced / download / 0");
    check(IdfShim::dev().http.live == 0 && !IdfShim::dev().handle_open, "AB-2stop", "the socket and slot closed");
  }
  struct Slow {
    const char* id;
    IdfShim::Http::Dns dns;
    uint32_t dns_ms, connect_ms, send_ms;
    size_t send_max;
    bool no_address, connect_never, ok;
  };
  const Slow slow[] = {
      {"AB-dns", IdfShim::Http::Dns::Later, 3000, 0, 0, 0, false, false, true},
      {"AB-connect", IdfShim::Http::Dns::Now, 0, 4000, 0, 0, false, false, true},
      {"AB-send", IdfShim::Http::Dns::Now, 0, 0, 3000, 7, false, false, true},
      {"AB-all", IdfShim::Http::Dns::Later, 3000, 3000, 3000, 5, false, false, true},
      {"AB-dnsnever", IdfShim::Http::Dns::Never, 0, 0, 0, 0, false, false, false},
      {"AB-dnsfail", IdfShim::Http::Dns::Fail, 0, 0, 0, 0, false, false, false},
      {"AB-dnsnoaddr", IdfShim::Http::Dns::Later, 100, 0, 0, 0, true, false, false},
      {"AB-connectnever", IdfShim::Http::Dns::Now, 0, 0, 0, 0, false, true, false},
      {"AB-sendlate", IdfShim::Http::Dns::Now, 0, 0, 20000, 0, false, false, false},
  };
  for (const Slow& c : slow) {
    World w;
    IdfShim::Http& h = IdfShim::dev().http;
    h.dns = c.dns;
    h.dns_ms = c.dns_ms;
    h.dns_no_address = c.no_address;
    h.connect_ms = c.connect_ms;
    h.connect_never = c.connect_never;
    h.send_ms = c.send_ms;
    h.send_max = c.send_max;
    check(w.authorize(), std::string(c.id) + "-a", "authorized");
    const Step st = w.run();
    const std::string id = c.id;
    if (c.ok) {
      check(st.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, id, "T04 after a slow start");
      check(h.request.find("GET /api/ota/artifacts/" + w.art + ".bin HTTP/1.1\r\nHost: hub.local:8000\r\n") == 0 &&
                h.request.size() > 80 && h.request.substr(h.request.size() - 4) == "\r\n\r\n",
            id + "-req", "the whole request was sent");
    } else {
      check(st.effect == StepEffect::Written, id + "-1", "T05");
      expectFailed(w, id, "download", "http_error", "0");
    }
    check(h.blocking == 0, id + "-nb", "no call that could wait");
  }
}

// ---- acceptance F3: fresh time immediately before T04 -------------------------------------

static uint32_t g_readAdvance = 0;
static void advanceOnRead() { g_coreNow += g_readAdvance; }

// Authorized with install_within_s = 1 (deadline base + kT02 + 1000); every
// unit up to, not including, the last readback chunk at base + kT02 + 10.
static void toLastReadback(World& w) {
  IdfShim::dev().http.max_chunk = 1024;
  check(w.authorize(1, 1), "TD-auth", "authorized (install_within_s 1)");
  const uint32_t t = w.base + kT02 + 10;
  w.exec(t);  // begin
  for (int n = 0; IdfShim::dev().ends == 0 && n < 1000; ++n) w.exec(t);
  check(IdfShim::dev().ends == 1, "TD-dl", "the download ended (D2 ran)");
  for (size_t i = 0; i + OtaExec::kBlock < w.img.size(); i += OtaExec::kBlock) w.exec(t);
}

static void testT04Deadline() {
  IdfShim::dev().on_app_read = nullptr;
  struct Case {
    const char* id;
    uint32_t base, entry, advance;  // entry: the last unit's Core time after base + kT02
    bool t04;
  };
  const Case cases[] = {
      {"TD-review", 0, 999, 100, false},          // the independent probe: 2,999 + 100 ms in the read
      {"TD-equal", 0, 999, 1, false},             // fresh time == deadline
      {"TD-before", 0, 998, 1, true},             // fresh time one ms before
      {"TD-none", 0, 999, 0, true},               // no time in the read
      {"TD-wrap", 0xFFFFFF00u - kT02, 999, 100, false},  // the deadline lies past the clock wrap
      {"TD-wrapok", 0xFFFFFF00u - kT02, 998, 1, true},
  };
  for (const Case& c : cases) {
    const std::string id = c.id;
    World w;
    w.base = c.base;
    toLastReadback(w);
    check(w.phase() == OtaCodes::kPhaseAuthorized && IdfShim::dev().set_boots == 0, id + "-pre",
          "AUTHORIZED, one readback chunk left");
    const int writes = w.st.writes;
    IdfShim::dev().on_app_read = advanceOnRead;
    g_readAdvance = c.advance;
    const Step st = w.exec(c.base + kT02 + c.entry);
    IdfShim::dev().on_app_read = nullptr;
    if (c.t04) {
      check(st.effect == StepEffect::Written && std::string(st.row) == "T04" &&
                w.phase() == OtaCodes::kPhaseVerified,
            id, "T04 VERIFIED in time");
      check(w.exec(c.base + kT02 + c.entry).effect == StepEffect::Written && IdfShim::dev().set_boots == 1, id + "-sw",
            "then the switch (the last guard passes)");
    } else {
      check(st.effect == StepEffect::Written && std::string(st.row) == "T05" && w.st.writes == writes + 1, id,
            "T05 written instead of T04 (one write, no VERIFIED record)");
      expectFailed(w, id, "verify", "install_timeout", std::to_string(w.img.size()));
    }
  }
  {  // time passes in a readback unit before the last: the next unit's entry check
    World v;
    IdfShim::dev().http.max_chunk = 1024;
    check(v.authorize(1, 1), "TM-a", "authorized");
    v.exec(kT02 + 10);
    for (int n = 0; IdfShim::dev().ends == 0 && n < 1000; ++n) v.exec(kT02 + 10);
    check(IdfShim::dev().ends == 1, "TM-dl", "the download ended (D2 ran)");
    IdfShim::dev().on_app_read = advanceOnRead;
    g_readAdvance = 2000;
    const Step mid = v.exec(kT02 + 10);  // one mid chunk; the clock jumps past the deadline inside it
    IdfShim::dev().on_app_read = nullptr;
    check(mid.effect == StepEffect::None && v.phase() == OtaCodes::kPhaseAuthorized, "TM-1", "no write in the unit");
    check(v.exec(g_coreNow).effect == StepEffect::Written, "TM-2", "T05 at the next unit");
    expectFailed(v, "TM", "verify", "install_timeout", std::to_string(v.img.size()));
  }
  {  // a failed final read with time left: readback_mismatch, never VERIFIED
    World w;
    IdfShim::dev().read_fail_at = static_cast<long>(w.img.size()) - 1;
    toLastReadback(w);
    check(w.exec(kT02 + 900).effect == StepEffect::Written, "TR-1", "T05");
    expectFailed(w, "TR", "verify", "readback_mismatch", std::to_string(w.img.size()));
  }
  {  // the last guard reads the clock too: VERIFIED in time, the clock moves before set_boot
    World w;
    toLastReadback(w);
    check(w.exec(kT02 + 900).effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseVerified, "TL-1", "T04");
    g_coreNow = kT02 + 1000;  // the switch call's own `now` is stale
    check(w.core->execute(w.s, kT02 + 900).effect == StepEffect::Written, "TL-2", "T05");
    expectFailed(w, "TL", "switch", "install_timeout", std::to_string(w.img.size()));
  }
}

// test/test_ota_post_boot.cpp reuses this harness (World, the fake store,
// the codec helpers) and brings its own main().
#if !defined(NG_OTA_EXEC_TEST_NO_MAIN)
int main(int argc, char** argv) {
  testHttpTiming();
  testHttpGrammar();
  testAdapterBounded();
  testT04Deadline();
  testCandidate(argc > 1 ? argv[1] : nullptr);
  testBuiltImages(argc, argv);
  testClassifier();
  testBuilders();
  testTransferPorts();
  testServiceAndEarlierBoot();
  testHappyPath(0, "OK");
  testHappyPath(97, "OK-partial");
  testDigestSizeImage();
  testTransport();
  testTimers();
  testOtadataAndSwitch();
  testJournalFaults();
  testPowerCuts();
  testGeneration();
  testDuplicatesAndGates();
  std::printf("ota execution: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
#endif
