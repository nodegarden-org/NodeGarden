// Host test: the ESP-IDF journal port (src/ota/journal_nvs_esp.cpp, the real
// adapter) over an NVS stub that answers as pinned ESP-IDF 4.4.7 does, then
// through readKey and selectRecord (§7.4 per-key classes, S1).
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I test/shim -I src test/test_journal_nvs_esp.cpp
//       src/ota/journal_nvs_esp.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp -o /tmp/t && /tmp/t
// Against the pinned <nvs.h> instead of test/shim/nvs.h, replace -I test/shim
// with -I <sdk>/esp32/include/{nvs_flash,esp_common}/include and
// -I <sdk>/esp32/dio_qspi/include (sdkconfig.h).
//
// The stub follows the 4.4.7 sources and libnvs_flash.a:
// * nvs_open(NVS_READONLY) of a namespace that does not exist: NOT_FOUND.
// * nvs_get_blob finds BLOB items only. A key stored under another type is
//   NOT_FOUND, not TYPE_MISMATCH (Storage::findItem drops the page's result).
//   A short buffer is INVALID_LENGTH with *length set to the size.
// * nvs_entry_find returns NULL when nothing matches and when its calloc
//   fails; nvs_entry_next frees the iterator when it returns NULL;
//   nvs_release_iterator frees it and accepts NULL.
// Faults beyond that are injected by hand. Iterators are never really freed
// during a case, so a use after free or a double release is seen, not UB.
// No write call exists in the shim or here: a write would not compile.
//
// Exit status: 0 all checks passed, 1 a check failed.
#include <nvs.h>

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "ota/journal_record.h"
#include "ota/journal_select.h"

using namespace OtaJournal;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-40s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// ---- NVS stub -----------------------------------------------------------

struct Item {
  std::string ns, key;
  nvs_type_t type;
  Bytes data;
  bool operator==(const Item& o) const { return ns == o.ns && key == o.key && type == o.type && data == o.data; }
};

struct nvs_opaque_iterator_t {
  std::vector<size_t> idx;
  size_t pos;
  bool alive;
};

namespace {

const nvs_handle_t kHandle = 0x5A;

struct Stub {
  std::vector<std::string> spaces;  // namespaces that exist
  std::vector<Item> items;
  // Faults, all off by default.
  esp_err_t openErr = ESP_OK, getErr = ESP_OK, usedErr = ESP_OK;
  bool allocFails = false;  // nvs_entry_find's calloc fails
  bool usedZero = false;    // the used count says 0 whatever is stored
  bool hideBlob = false;    // nvs_get_blob misses a BLOB item too
  bool wrongNs = false;     // nvs_entry_info names another namespace
  bool lieLen = false;      // nvs_get_blob says Ok with *length > cap
  // Observations, per read.
  int opens = 0, closes = 0, gets = 0, useds = 0, finds = 0, infos = 0, nexts = 0, releases = 0;
  bool open = false, opened = false;
  std::vector<std::string> misuse;
  std::vector<nvs_opaque_iterator_t*> iters;
};

Stub g;

void misuse(const std::string& what) { g.misuse.push_back(what); }

bool alive(nvs_iterator_t it, const char* call) {
  bool known = false;
  for (size_t i = 0; i < g.iters.size(); ++i) known = known || g.iters[i] == it;
  if (it == nullptr || !known || !it->alive) {
    misuse(std::string(call) + " on a dead or NULL iterator");
    return false;
  }
  return true;
}

size_t span(const Item& it) {
  const size_t chunks = (it.data.size() + 31) / 32;
  if (it.type == NVS_TYPE_BLOB) return 2 + chunks;  // BLOB_DATA + BLOB_IDX
  if (it.type == NVS_TYPE_STR) return 1 + chunks;
  return 1;
}

void resetStub() {
  for (size_t i = 0; i < g.iters.size(); ++i) delete g.iters[i];
  g = Stub();
}

void resetCounters() {
  g.opens = g.closes = g.gets = g.useds = g.finds = g.infos = g.nexts = g.releases = 0;
  g.opened = false;
  g.misuse.clear();
}

}  // namespace

extern "C" esp_err_t nvs_open(const char* name, nvs_open_mode_t mode, nvs_handle_t* out) {
  ++g.opens;
  if (mode != NVS_READONLY) misuse("nvs_open not NVS_READONLY");
  if (std::strcmp(name, "ng_ota") != 0) misuse("nvs_open of another namespace");
  if (g.open) misuse("nvs_open with a handle open");
  if (g.openErr != ESP_OK) return g.openErr;
  bool exists = false;
  for (size_t i = 0; i < g.spaces.size(); ++i) exists = exists || g.spaces[i] == name;
  if (!exists) return ESP_ERR_NVS_NOT_FOUND;
  g.open = g.opened = true;
  *out = kHandle;
  return ESP_OK;
}

extern "C" esp_err_t nvs_get_blob(nvs_handle_t h, const char* key, void* out, size_t* length) {
  ++g.gets;
  if (!g.open || h != kHandle) misuse("nvs_get_blob without an open handle");
  if (g.getErr != ESP_OK) {
    if (out != nullptr) std::memset(out, 0xA5, *length);
    return g.getErr;
  }
  const Item* hit = nullptr;
  for (size_t i = 0; i < g.items.size(); ++i) {
    const Item& it = g.items[i];
    if (it.ns == "ng_ota" && it.key == key && it.type == NVS_TYPE_BLOB && !g.hideBlob) hit = &it;
  }
  if (hit == nullptr) return ESP_ERR_NVS_NOT_FOUND;  // also for another stored type
  if (g.lieLen) {
    *length += 1;
    return ESP_OK;
  }
  if (out == nullptr) {
    *length = hit->data.size();
    return ESP_OK;
  }
  if (*length < hit->data.size()) {
    *length = hit->data.size();
    return ESP_ERR_NVS_INVALID_LENGTH;
  }
  *length = hit->data.size();
  if (!hit->data.empty()) std::memcpy(out, hit->data.data(), hit->data.size());
  return ESP_OK;
}

extern "C" esp_err_t nvs_get_used_entry_count(nvs_handle_t h, size_t* used) {
  ++g.useds;
  if (!g.open || h != kHandle) misuse("nvs_get_used_entry_count without an open handle");
  *used = 0;
  if (g.usedErr != ESP_OK) return g.usedErr;
  for (size_t i = 0; i < g.items.size(); ++i)
    if (g.items[i].ns == "ng_ota") *used += span(g.items[i]);
  if (g.usedZero) *used = 0;
  return ESP_OK;
}

extern "C" nvs_iterator_t nvs_entry_find(const char* part, const char* ns, nvs_type_t type) {
  ++g.finds;
  if (part == nullptr || std::strcmp(part, "nvs") != 0) misuse("nvs_entry_find of another partition");
  if (ns == nullptr || std::strcmp(ns, "ng_ota") != 0) misuse("nvs_entry_find of another namespace");
  if (type != NVS_TYPE_ANY) misuse("nvs_entry_find not NVS_TYPE_ANY");
  if (g.allocFails) return nullptr;
  nvs_opaque_iterator_t* it = new nvs_opaque_iterator_t();
  for (size_t i = 0; i < g.items.size(); ++i)
    if (ns != nullptr && g.items[i].ns == ns && (type == NVS_TYPE_ANY || g.items[i].type == type)) it->idx.push_back(i);
  if (it->idx.empty()) {
    delete it;  // calloc'd, then freed
    return nullptr;
  }
  it->pos = 0;
  it->alive = true;
  g.iters.push_back(it);
  return it;
}

extern "C" void nvs_entry_info(nvs_iterator_t it, nvs_entry_info_t* out) {
  ++g.infos;
  std::memset(out, 0, sizeof *out);
  if (!alive(it, "nvs_entry_info")) return;
  const Item& item = g.items[it->idx[it->pos]];
  std::strncpy(out->namespace_name, g.wrongNs ? "ng_otb" : item.ns.c_str(), sizeof out->namespace_name);
  std::strncpy(out->key, item.key.c_str(), sizeof out->key);
  out->type = item.type;
}

extern "C" nvs_iterator_t nvs_entry_next(nvs_iterator_t it) {
  ++g.nexts;
  if (!alive(it, "nvs_entry_next")) return nullptr;
  if (++it->pos < it->idx.size()) return it;
  it->alive = false;  // freed by the SDK
  return nullptr;
}

extern "C" void nvs_release_iterator(nvs_iterator_t it) {
  if (it == nullptr) return;  // allowed, frees nothing
  ++g.releases;
  if (alive(it, "nvs_release_iterator")) it->alive = false;
}

extern "C" void nvs_close(nvs_handle_t h) {
  ++g.closes;
  if (!g.open || h != kHandle) misuse("nvs_close without an open handle");
  g.open = false;
}

// ---- records (as test_journal_select.cpp) --------------------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static void idle(Record& r) {
  std::memset(&r, 0, sizeof r);
  r.record_seq = 2;
  pat(r.assoc_generation, 1);
  r.assoc_ordinal = 3;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, 3);
  r.last_running_len = 1055952;
  r.hw_op_seq = 4;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  check(encode(r, b.data()) == Check::Ok, "fixture", "fixture record must encode");
  return b;
}

static Bytes validBlob() {
  Record r;
  idle(r);
  return enc(r);
}

static Bytes i1Blob() {
  Record r;
  idle(r);
  r.record_seq = 1;
  r.life_flags = kLifeInitIncomplete;
  return enc(r);
}

// ---- cases --------------------------------------------------------------

static void put(const char* ns, const char* key, nvs_type_t type, const Bytes& data) {
  bool exists = false;
  for (size_t i = 0; i < g.spaces.size(); ++i) exists = exists || g.spaces[i] == ns;
  if (!exists) g.spaces.push_back(ns);
  g.items.push_back(Item{ns, key, type, data});
}

static Bytes scalar(nvs_type_t t) {
  if (t == NVS_TYPE_STR) return Bytes{'h', 'i', 0};
  const size_t n = (t & 0x0f) == 0 ? 1 : static_cast<size_t>(t & 0x0f);
  return Bytes(n, 0x07);
}

static const char* typeName(nvs_type_t t) {
  switch (t) {
    case NVS_TYPE_U8: return "u8";
    case NVS_TYPE_I8: return "i8";
    case NVS_TYPE_U16: return "u16";
    case NVS_TYPE_I16: return "i16";
    case NVS_TYPE_U32: return "u32";
    case NVS_TYPE_I32: return "i32";
    case NVS_TYPE_U64: return "u64";
    case NVS_TYPE_I64: return "i64";
    case NVS_TYPE_STR: return "str";
    case NVS_TYPE_BLOB: return "blob";
    case NVS_TYPE_ANY: return "any";
  }
  return "?";
}

static const nvs_type_t kWrongTypes[] = {NVS_TYPE_U8,  NVS_TYPE_I8,  NVS_TYPE_U16, NVS_TYPE_I16, NVS_TYPE_U32,
                                         NVS_TYPE_I32, NVS_TYPE_U64, NVS_TYPE_I64, NVS_TYPE_STR};

static KeyRead gA, gB;
static SelectScratch gScratch;

// How one read used the iterator: not at all, walked to the end (the SDK
// freed it), or stopped early (the adapter released it).
enum class Walk { None, ToEnd, Released };

struct Use {
  Walk walk;
  int infos;  // entries looked at; -1 = don't care
};

static void readOne(const std::string& id, const char* key, KeyRead* out, const Use& u) {
  EspNvsJournalReader port;
  const std::vector<Item> before = g.items;
  resetCounters();
  readKey(port, key, out);
  const std::string k = id + "/" + key;
  for (size_t i = 0; i < g.misuse.size(); ++i) check(false, k, "stub misuse: " + g.misuse[i]);
  check(g.opens == 1, k, "exactly one nvs_open");
  check(g.closes == (g.opened ? 1 : 0), k, "nvs_close once after a successful nvs_open, else never");
  check(!g.open, k, "no handle left open");
  for (size_t i = 0; i < g.iters.size(); ++i) check(!g.iters[i]->alive, k, "no iterator left alive");
  check(g.items == before, k, "store unchanged");
  if (u.walk == Walk::None) {
    check(g.finds == 0 && g.useds == 0 && g.infos == 0, k, "no presence walk");
  } else {
    check(g.useds == 1 && g.finds == 1, k, "one used count and one nvs_entry_find");
    check(g.releases == (u.walk == Walk::Released ? 1 : 0), k,
          u.walk == Walk::Released ? "one release on an early stop" : "no release after nvs_entry_next's NULL");
  }
  if (u.infos >= 0) check(g.infos == u.infos, k, "entries looked at " + std::to_string(g.infos));
}

static bool zeroRecord(const Record& r) {
  static const Record z = Record();
  return std::memcmp(&r, &z, sizeof r) == 0;
}

static void expectClass(const std::string& id, const KeyRead& r, KeyClass cls) {
  check(r.cls == cls, id, std::string("class ") + keyClassName(r.cls) + " want " + keyClassName(cls));
  if (cls == KeyClass::ReadError || cls == KeyClass::Missing) {
    bool zero = r.len == 0 && !r.mark.present && r.mark.mark == 0 && zeroRecord(r.rec);
    for (size_t i = 0; i < kRecordSize; ++i) zero = zero && r.blob[i] == 0;
    check(zero, id, "no bytes, record or mark kept");
  }
}

static Selection selectPair(const std::string& id, Rule rule) {
  const Selection s = selectRecord(gA, gB, &gScratch);
  check(s.rule == rule, id, std::string("rule ") + ruleName(s.rule) + " want " + ruleName(rule));
  return s;
}

// Every wrong-type and unexplained-NOT_FOUND case: S1, nothing selected,
// no mark, retry next boot.
static void expectS1(const std::string& id) {
  const Selection s = selectPair(id, Rule::S1);
  check(s.state == State::ReadError, id, std::string("state ") + stateName(s.state));
  check(s.holder == Holder::None, id, "no selected record");
  check(s.next == Next::RetryNextBoot, id, std::string("next ") + nextName(s.next));
  check(!s.reportMark.present && !s.maxMark.present, id, "no reported or maximum mark");
}

static void testDirect() {
  // Correct BLOB: read directly, no walk.
  resetStub();
  put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, validBlob());
  readOne("blob", kKeyA, &gA, Use{Walk::None, 0});
  expectClass("blob", gA, KeyClass::Valid1);

  // Explicit TYPE_MISMATCH and other errors from nvs_get_blob: Error, no walk.
  const esp_err_t errs[] = {ESP_ERR_NVS_TYPE_MISMATCH, ESP_ERR_NVS_NOT_INITIALIZED, ESP_ERR_NVS_INVALID_HANDLE,
                            ESP_ERR_NVS_INVALID_LENGTH, ESP_FAIL};
  for (size_t i = 0; i < sizeof errs / sizeof errs[0]; ++i) {
    const std::string id = "get_err_0x" + std::to_string(errs[i]);
    resetStub();
    put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, validBlob());
    g.getErr = errs[i];
    readOne(id, kKeyA, &gA, Use{Walk::None, 0});
    expectClass(id, gA, KeyClass::ReadError);
  }

  // Oversized BLOB: the SDK's INVALID_LENGTH, bytes never read (A-4).
  const size_t sizes[] = {kRecordSize + 1, 800, 4000};
  for (size_t i = 0; i < 3; ++i) {
    const std::string id = "oversize_" + std::to_string(sizes[i]);
    resetStub();
    put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, Bytes(sizes[i], 0x4E));
    put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
    readOne(id, kKeyA, &gA, Use{Walk::None, 0});
    readOne(id, kKeyB, &gB, Use{Walk::None, 0});
    expectClass(id, gA, KeyClass::ReadError);
    expectS1(id);
  }

  // A port that claims more bytes than cap.
  resetStub();
  put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, validBlob());
  g.lieLen = true;
  readOne("lie_len", kKeyA, &gA, Use{Walk::None, 0});
  expectClass("lie_len", gA, KeyClass::ReadError);
  // The adapter itself says Error, not only readKey's own length check.
  EspNvsJournalReader port;
  uint8_t buf[kRecordSize];
  size_t len = 0;
  check(port.readBlob(kKeyA, buf, sizeof buf, &len) == ReadStatus::Error, "lie_len", "adapter returns Error");
  check(len == 0, "lie_len", "no length handed out");

  // nvs_open: NOT_FOUND for a missing namespace; other errors are Error.
  resetStub();
  readOne("no_namespace", kKeyA, &gA, Use{Walk::None, 0});
  readOne("no_namespace", kKeyB, &gB, Use{Walk::None, 0});
  check(g.gets == 0, "no_namespace", "no nvs_get_blob without a handle");
  expectClass("no_namespace", gA, KeyClass::Missing);
  expectClass("no_namespace", gB, KeyClass::Missing);
  selectPair("no_namespace", Rule::S10);
  const esp_err_t openErrs[] = {ESP_ERR_NVS_NOT_INITIALIZED, ESP_ERR_NVS_PART_NOT_FOUND, ESP_FAIL};
  for (size_t i = 0; i < 3; ++i) {
    const std::string id = "open_err_0x" + std::to_string(openErrs[i]);
    resetStub();
    put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, validBlob());
    g.openErr = openErrs[i];
    readOne(id, kKeyA, &gA, Use{Walk::None, 0});
    expectClass(id, gA, KeyClass::ReadError);
  }
}

static void testMissing() {
  // Namespace present but empty: used 0 and nvs_entry_find NULL agree.
  resetStub();
  g.spaces.push_back("ng_ota");
  readOne("empty_ns", kKeyA, &gA, Use{Walk::ToEnd, 0});
  readOne("empty_ns", kKeyB, &gB, Use{Walk::ToEnd, 0});
  expectClass("empty_ns", gA, KeyClass::Missing);
  expectClass("empty_ns", gB, KeyClass::Missing);
  selectPair("empty_ns", Rule::S10);

  // Unrelated keys: near names, other types, and the exact names in other
  // namespaces (which nvs_entry_find never lists). The whole walk is made.
  resetStub();
  put("ng_ota", "jrnl_ab", NVS_TYPE_U8, scalar(NVS_TYPE_U8));
  put("ng_ota", "jrnl_", NVS_TYPE_STR, scalar(NVS_TYPE_STR));
  put("ng_ota", "JRNL_A", NVS_TYPE_BLOB, validBlob());
  put("ng_ota", "jrnl_c", NVS_TYPE_BLOB, validBlob());
  put("ng_cfg", "jrnl_a", NVS_TYPE_U32, scalar(NVS_TYPE_U32));
  put("ng_cfg", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  readOne("unrelated", kKeyA, &gA, Use{Walk::ToEnd, 4});
  readOne("unrelated", kKeyB, &gB, Use{Walk::ToEnd, 4});
  expectClass("unrelated", gA, KeyClass::Missing);
  expectClass("unrelated", gB, KeyClass::Missing);
  selectPair("unrelated", Rule::S10);

  // Genuinely missing next to Valid1 keeps S9 (degraded); the walk sees
  // jrnl_b and does not take it for jrnl_a.
  resetStub();
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  readOne("missing+valid", kKeyA, &gA, Use{Walk::ToEnd, 1});
  readOne("missing+valid", kKeyB, &gB, Use{Walk::None, 0});
  expectClass("missing+valid", gA, KeyClass::Missing);
  expectClass("missing+valid", gB, KeyClass::Valid1);
  const Selection s = selectPair("missing+valid", Rule::S9);
  check(s.holder == Holder::B && s.next == Next::AwaitBaseline, "missing+valid", "degraded on jrnl_b, R-D2");

  // An empty namespace explains a NULL iterator even when the allocation
  // failed: still Missing.
  resetStub();
  g.spaces.push_back("ng_ota");
  g.allocFails = true;
  readOne("empty_ns_alloc", kKeyA, &gA, Use{Walk::ToEnd, 0});
  expectClass("empty_ns_alloc", gA, KeyClass::Missing);
}

static void testWrongType() {
  for (size_t t = 0; t < sizeof kWrongTypes / sizeof kWrongTypes[0]; ++t) {
    const nvs_type_t wt = kWrongTypes[t];
    const std::string ty = typeName(wt);

    // Next to a missing key (the old adapter: S10).
    std::string id = "wrong_" + ty + "+missing";
    resetStub();
    put("ng_ota", "jrnl_a", wt, scalar(wt));
    readOne(id, kKeyA, &gA, Use{Walk::Released, 1});
    readOne(id, kKeyB, &gB, Use{Walk::ToEnd, 1});
    expectClass(id, gA, KeyClass::ReadError);
    expectClass(id, gB, KeyClass::Missing);
    expectS1(id);

    // Next to Valid1 (the old adapter: S9).
    id = "wrong_" + ty + "+valid";
    resetStub();
    put("ng_ota", "jrnl_a", wt, scalar(wt));
    put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
    readOne(id, kKeyA, &gA, Use{Walk::Released, 1});
    readOne(id, kKeyB, &gB, Use{Walk::None, 0});
    expectClass(id, gA, KeyClass::ReadError);
    expectClass(id, gB, KeyClass::Valid1);
    expectS1(id);

    // Next to I1 (the old adapter: S3, initializing, complete I2 over it).
    id = "i1+wrong_" + ty;
    resetStub();
    put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, i1Blob());
    put("ng_ota", "jrnl_b", wt, scalar(wt));
    readOne(id, kKeyA, &gA, Use{Walk::None, 0});
    readOne(id, kKeyB, &gB, Use{Walk::Released, 2});
    expectClass(id, gA, KeyClass::Valid1);
    check((gA.rec.life_flags & kLifeInitIncomplete) != 0, id, "jrnl_a is I1");
    expectClass(id, gB, KeyClass::ReadError);
    expectS1(id);
  }

  // Both keys of another type.
  resetStub();
  put("ng_ota", "jrnl_a", NVS_TYPE_STR, scalar(NVS_TYPE_STR));
  put("ng_ota", "jrnl_b", NVS_TYPE_U32, scalar(NVS_TYPE_U32));
  readOne("both_wrong", kKeyA, &gA, Use{Walk::Released, 1});
  readOne("both_wrong", kKeyB, &gB, Use{Walk::Released, 2});
  expectClass("both_wrong", gA, KeyClass::ReadError);
  expectClass("both_wrong", gB, KeyClass::ReadError);
  expectS1("both_wrong");

  // The exact key first, in the middle and last among unrelated keys: the
  // walk stops on it and releases the iterator once.
  for (int at = 0; at < 3; ++at) {
    const std::string id = "wrong_at_" + std::to_string(at);
    resetStub();
    const char* others[] = {"boot_cnt", "jrnl_ab", "ng_x"};
    for (int i = 0; i < 3; ++i) {
      if (i == at) put("ng_ota", "jrnl_a", NVS_TYPE_I32, scalar(NVS_TYPE_I32));
      put("ng_ota", others[i], NVS_TYPE_U16, scalar(NVS_TYPE_U16));
    }
    put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
    readOne(id, kKeyA, &gA, Use{Walk::Released, at + 1});
    check(g.nexts == at, id, "nvs_entry_next only up to the match");
    readOne(id, kKeyB, &gB, Use{Walk::None, 0});
    expectClass(id, gA, KeyClass::ReadError);
    expectS1(id);
  }
  // ... and as the very last entry.
  resetStub();
  put("ng_ota", "ng_x", NVS_TYPE_U8, scalar(NVS_TYPE_U8));
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  put("ng_ota", "jrnl_a", NVS_TYPE_U64, scalar(NVS_TYPE_U64));
  readOne("wrong_last", kKeyA, &gA, Use{Walk::Released, 3});
  readOne("wrong_last", kKeyB, &gB, Use{Walk::None, 0});
  expectS1("wrong_last");
}

static void testUnusual() {
  // The key is listed as a BLOB, yet nvs_get_blob said NOT_FOUND.
  resetStub();
  put("ng_ota", "jrnl_a", NVS_TYPE_BLOB, validBlob());
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  g.hideBlob = true;
  readOne("blob_listed_unread", kKeyA, &gA, Use{Walk::Released, 1});
  readOne("blob_listed_unread", kKeyB, &gB, Use{Walk::Released, 2});
  expectClass("blob_listed_unread", gA, KeyClass::ReadError);
  expectS1("blob_listed_unread");

  // nvs_entry_find NULL although the namespace holds entries (its calloc
  // failed): not proof of absence.
  resetStub();
  put("ng_ota", "boot_cnt", NVS_TYPE_U8, scalar(NVS_TYPE_U8));
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  g.allocFails = true;
  readOne("alloc_fails", kKeyA, &gA, Use{Walk::ToEnd, 0});
  readOne("alloc_fails", kKeyB, &gB, Use{Walk::None, 0});
  expectClass("alloc_fails", gA, KeyClass::ReadError);
  expectS1("alloc_fails");

  // Entries listed while the used count says 0: the early exit releases.
  resetStub();
  put("ng_ota", "boot_cnt", NVS_TYPE_U8, scalar(NVS_TYPE_U8));
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  g.usedZero = true;
  readOne("used_zero", kKeyA, &gA, Use{Walk::Released, 0});
  readOne("used_zero", kKeyB, &gB, Use{Walk::None, 0});
  expectClass("used_zero", gA, KeyClass::ReadError);
  expectS1("used_zero");

  // The used count itself fails.
  resetStub();
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  g.usedErr = ESP_ERR_NVS_INVALID_HANDLE;
  resetCounters();
  EspNvsJournalReader port;
  readKey(port, kKeyA, &gA);
  check(g.useds == 1 && g.finds == 0 && g.closes == 1 && g.misuse.empty(), "used_err", "no walk, handle closed");
  expectClass("used_err", gA, KeyClass::ReadError);

  // The iterator names another namespace than the one asked for.
  resetStub();
  put("ng_ota", "boot_cnt", NVS_TYPE_U8, scalar(NVS_TYPE_U8));
  put("ng_ota", "jrnl_b", NVS_TYPE_BLOB, validBlob());
  g.wrongNs = true;
  readOne("wrong_ns", kKeyA, &gA, Use{Walk::Released, 1});
  expectClass("wrong_ns", gA, KeyClass::ReadError);
}

int main() {
  testDirect();
  testMissing();
  testWrongType();
  testUnusual();
  resetStub();
  std::printf("journal nvs adapter: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
