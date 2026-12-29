// Host test: the ESP-IDF journal write port (src/ota/journal_nvs_esp_write.cpp,
// the real adapter, over the real read adapter journal_nvs_esp.cpp) against
// an NVS stub that answers as pinned ESP-IDF 4.4.7 does, then the W1-W5
// writer through it end to end.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -DNG_NVS_SHIM_WRITE -I test/shim -I src
//       test/test_journal_nvs_esp_write.cpp src/ota/journal_nvs_esp_write.cpp
//       src/ota/journal_nvs_esp.cpp src/ota/journal_write.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp -o /tmp/t && /tmp/t
// Against the pinned <nvs.h> instead of test/shim/nvs.h, replace -I test/shim
// with -I <sdk>/esp32/include/{nvs_flash,esp_common}/include and
// -I <sdk>/esp32/dio_qspi/include (sdkconfig.h).
//
// The stub follows the 4.4.7 sources and libnvs_flash.a: nvs_open(NVS_READONLY)
// of a missing namespace is NOT_FOUND, nvs_open(NVS_READWRITE) creates it;
// nvs_set_blob stores at once (a handle opened read-only gets READ_ONLY);
// nvs_commit only checks the handle. ESP_ERR_NVS_REMOVE_FAILED from
// nvs_set_blob comes with the value written, as the header documents. Every
// call is logged, so the exact sequence and the handle lifetime are checked.
//
// Exit status: 0 all checks passed, 1 a check failed.
#include <nvs.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_write.h"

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
typedef std::vector<std::string> Log;

// ---- NVS stub -----------------------------------------------------------

struct Item {
  std::string ns, key;
  nvs_type_t type;
  Bytes data;
};

struct Handle {
  std::string ns;
  bool rw, open;
};

struct Iter {
  std::string ns;
  size_t pos;
  bool live;
};

struct Stub {
  std::vector<std::string> namespaces;
  std::vector<Item> items;
  std::vector<Handle> handles;
  std::vector<std::unique_ptr<Iter>> iters;  // kept until reset: no real free
  esp_err_t openErr = ESP_OK;
  esp_err_t setErr = ESP_OK;
  bool setErrWithEffect = false;
  esp_err_t commitErr = ESP_OK;
  Log log;
  int misuse = 0;

  bool hasNs(const std::string& ns) const {
    for (const std::string& n : namespaces)
      if (n == ns) return true;
    return false;
  }
  Item* find(const std::string& ns, const std::string& key) {
    for (Item& it : items)
      if (it.ns == ns && it.key == key) return &it;
    return nullptr;
  }
  void putBlob(const std::string& ns, const std::string& key, const Bytes& v) {
    if (!hasNs(ns)) namespaces.push_back(ns);
    Item* it = find(ns, key);
    if (it) {
      it->type = NVS_TYPE_BLOB;
      it->data = v;
    } else {
      items.push_back(Item{ns, key, NVS_TYPE_BLOB, v});
    }
  }
  Handle* handle(nvs_handle_t h) {
    if (h == 0 || h > handles.size() || !handles[h - 1].open) {
      ++misuse;
      return nullptr;
    }
    return &handles[h - 1];
  }
  int openHandles() const {
    int n = 0;
    for (const Handle& h : handles) n += h.open ? 1 : 0;
    return n;
  }
  int liveIters() const {
    int n = 0;
    for (const auto& i : iters) n += i->live ? 1 : 0;
    return n;
  }
  size_t nextIn(const std::string& ns, size_t from) const {
    for (size_t i = from; i < items.size(); ++i)
      if (items[i].ns == ns) return i;
    return items.size();
  }
};

static Stub g;

static void reset() { g = Stub(); }

extern "C" {

esp_err_t nvs_open(const char* name, nvs_open_mode_t mode, nvs_handle_t* out) {
  g.log.push_back(std::string("open ") + name + (mode == NVS_READWRITE ? " rw" : " ro"));
  if (g.openErr != ESP_OK) return g.openErr;
  if (!g.hasNs(name)) {
    if (mode != NVS_READWRITE) return ESP_ERR_NVS_NOT_FOUND;
    g.namespaces.push_back(name);
  }
  g.handles.push_back(Handle{name, mode == NVS_READWRITE, true});
  *out = static_cast<nvs_handle_t>(g.handles.size());
  return ESP_OK;
}

void nvs_close(nvs_handle_t h) {
  g.log.push_back("close");
  Handle* hd = g.handle(h);
  if (hd) hd->open = false;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char* key, void* out, size_t* length) {
  g.log.push_back(std::string("get ") + key);
  Handle* hd = g.handle(h);
  if (!hd) return ESP_ERR_NVS_INVALID_HANDLE;
  Item* it = g.find(hd->ns, key);
  if (!it || it->type != NVS_TYPE_BLOB) return ESP_ERR_NVS_NOT_FOUND;  // 4.4.7 (A-6)
  if (*length < it->data.size()) {
    *length = it->data.size();
    return ESP_ERR_NVS_INVALID_LENGTH;
  }
  if (!it->data.empty()) std::memcpy(out, it->data.data(), it->data.size());
  *length = it->data.size();
  return ESP_OK;
}

esp_err_t nvs_get_used_entry_count(nvs_handle_t h, size_t* used) {
  Handle* hd = g.handle(h);
  if (!hd) return ESP_ERR_NVS_INVALID_HANDLE;
  size_t n = 0;
  for (const Item& it : g.items) n += it.ns == hd->ns ? 1 : 0;
  *used = n;
  return ESP_OK;
}

nvs_iterator_t nvs_entry_find(const char*, const char* ns, nvs_type_t) {
  const size_t pos = g.nextIn(ns, 0);
  if (pos == g.items.size()) return nullptr;
  g.iters.push_back(std::unique_ptr<Iter>(new Iter{ns, pos, true}));
  return reinterpret_cast<nvs_iterator_t>(g.iters.back().get());
}

nvs_iterator_t nvs_entry_next(nvs_iterator_t it) {
  Iter* i = reinterpret_cast<Iter*>(it);
  if (!i || !i->live) {
    ++g.misuse;
    return nullptr;
  }
  i->pos = g.nextIn(i->ns, i->pos + 1);
  if (i->pos == g.items.size()) {
    i->live = false;  // freed
    return nullptr;
  }
  return it;
}

void nvs_entry_info(nvs_iterator_t it, nvs_entry_info_t* info) {
  Iter* i = reinterpret_cast<Iter*>(it);
  std::memset(info, 0, sizeof *info);
  if (!i || !i->live) {
    ++g.misuse;
    return;
  }
  const Item& item = g.items[i->pos];
  std::strncpy(info->namespace_name, item.ns.c_str(), sizeof info->namespace_name - 1);
  std::strncpy(info->key, item.key.c_str(), sizeof info->key - 1);
  info->type = item.type;
}

void nvs_release_iterator(nvs_iterator_t it) {
  Iter* i = reinterpret_cast<Iter*>(it);
  if (!i) return;
  if (!i->live) ++g.misuse;
  i->live = false;
}

esp_err_t nvs_set_blob(nvs_handle_t h, const char* key, const void* value, size_t length) {
  g.log.push_back(std::string("set ") + key + " " + std::to_string(length));
  Handle* hd = g.handle(h);
  if (!hd) return ESP_ERR_NVS_INVALID_HANDLE;
  if (!hd->rw) return ESP_ERR_NVS_READ_ONLY;
  const uint8_t* p = static_cast<const uint8_t*>(value);
  if (g.setErr != ESP_OK) {
    if (g.setErrWithEffect) g.putBlob(hd->ns, key, Bytes(p, p + length));
    return g.setErr;
  }
  g.putBlob(hd->ns, key, Bytes(p, p + length));
  return ESP_OK;
}

esp_err_t nvs_commit(nvs_handle_t h) {
  g.log.push_back("commit");
  if (!g.handle(h)) return ESP_ERR_NVS_INVALID_HANDLE;
  return g.commitErr;
}

}  // extern "C"

// ---- helpers --------------------------------------------------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static Record baselineR() {
  Record r;
  std::memset(&r, 0, sizeof r);
  pat(r.assoc_generation, 1);
  r.assoc_ordinal = 3;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 77);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, 3);
  r.last_running_len = 1055952;
  r.hw_op_seq = 200;
  return r;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  if (encode(r, b.data()) != Check::Ok) {
    std::printf("SETUP: encode failed\n");
    std::exit(2);
  }
  return b;
}

static Bytes image(int seed) {
  Bytes b(kRecordSize);
  for (size_t i = 0; i < b.size(); ++i) b[i] = static_cast<uint8_t>(seed + i * 7);
  return b;
}

static std::string join(const Log& l) {
  std::string s;
  for (const std::string& x : l) s += (s.empty() ? "" : " | ") + x;
  return s;
}

static void expectLog(const std::string& id, const Log& want) {
  check(g.log == want, id, "calls [" + join(g.log) + "], expected [" + join(want) + "]");
  check(g.openHandles() == 0 && g.liveIters() == 0 && g.misuse == 0, id, "no open handle, no live iterator, no misuse");
}

static const Bytes* stored(const char* key) {
  Item* it = g.find(kNamespace, key);
  return it && it->type == NVS_TYPE_BLOB ? &it->data : nullptr;
}

static bool storedIs(const char* key, const Bytes& want) { return stored(key) && *stored(key) == want; }

// ---- 1: the write call ------------------------------------------------------

static void testWriteBlob() {
  EspNvsJournalStore port;
  const Log ok = {"open ng_ota rw", "set jrnl_a 752", "commit", "close"};
  {
    reset();
    const Bytes img = image(1);
    check(port.writeBlob(kKeyA, img.data(), img.size()), "write/ok_new_namespace", "true");
    expectLog("write/ok_new_namespace", ok);
    check(storedIs(kKeyA, img), "write/ok_new_namespace", "bytes stored in ng_ota/jrnl_a");
  }
  {
    reset();
    g.putBlob(kNamespace, kKeyB, image(2));
    g.putBlob("ng_cfg", kKeyB, image(3));
    const Bytes img = image(4);
    check(port.writeBlob(kKeyB, img.data(), img.size()), "write/ok_replace", "true");
    expectLog("write/ok_replace", {"open ng_ota rw", "set jrnl_b 752", "commit", "close"});
    check(storedIs(kKeyB, img) && g.find("ng_cfg", kKeyB) && g.find("ng_cfg", kKeyB)->data == image(3) && !stored(kKeyA),
          "write/ok_replace",
          "only ng_ota/jrnl_b changed");
  }
  // Refused before any NVS call: other keys, other lengths.
  const char* const badKeys[] = {"jrnl_c", "jrnl_", "jrnl_ab", "JRNL_A", "ng_ota", ""};
  for (const char* k : badKeys) {
    reset();
    const Bytes img = image(5);
    check(!port.writeBlob(k, img.data(), img.size()), std::string("write/key_") + k, "false");
    expectLog(std::string("write/key_") + k, {});
  }
  const size_t badLens[] = {0, 16, 751, 753, 4000};
  for (size_t n : badLens) {
    reset();
    const Bytes img(n ? n : 1, 0xAB);
    check(!port.writeBlob(kKeyA, img.data(), n), "write/len_" + std::to_string(n), "false");
    expectLog("write/len_" + std::to_string(n), {});
  }
  // nvs_open fails: nothing else, no close (there is no handle).
  const esp_err_t openErrs[] = {ESP_FAIL, ESP_ERR_NVS_NOT_INITIALIZED, ESP_ERR_NVS_PART_NOT_FOUND, ESP_ERR_NVS_NOT_ENOUGH_SPACE};
  for (esp_err_t e : openErrs) {
    reset();
    g.openErr = e;
    const Bytes img = image(6);
    const std::string id = "write/open_err_" + std::to_string(e);
    check(!port.writeBlob(kKeyA, img.data(), img.size()), id, "false");
    expectLog(id, {"open ng_ota rw"});
  }
  // nvs_set_blob fails, with and without the value written: no commit, closed.
  struct SetErr {
    esp_err_t err;
    bool effect;
  };
  const SetErr setErrs[] = {{ESP_ERR_NVS_NOT_ENOUGH_SPACE, false}, {ESP_FAIL, false}, {ESP_ERR_NVS_REMOVE_FAILED, true}};
  for (const SetErr& se : setErrs) {
    reset();
    g.putBlob(kNamespace, kKeyA, image(7));
    g.setErr = se.err;
    g.setErrWithEffect = se.effect;
    const Bytes img = image(8);
    const std::string id = "write/set_err_" + std::to_string(se.err);
    check(!port.writeBlob(kKeyA, img.data(), img.size()), id, "false");
    expectLog(id, {"open ng_ota rw", "set jrnl_a 752", "close"});
    check(storedIs(kKeyA, se.effect ? img : image(7)), id, se.effect ? "written although an error" : "unchanged");
  }
  // nvs_commit fails: false, closed.
  {
    reset();
    g.commitErr = ESP_FAIL;
    const Bytes img = image(9);
    check(!port.writeBlob(kKeyA, img.data(), img.size()), "write/commit_err", "false");
    expectLog("write/commit_err", ok);
  }
  // Reads are the read adapter's: read-only handle.
  {
    reset();
    g.putBlob(kNamespace, kKeyA, image(10));
    uint8_t buf[kRecordSize];
    size_t len = 0;
    check(port.readBlob(kKeyA, buf, sizeof buf, &len) == ReadStatus::Ok && len == kRecordSize &&
              std::memcmp(buf, image(10).data(), kRecordSize) == 0,
          "read/ok", "Ok, bytes");
    expectLog("read/ok", {"open ng_ota ro", "get jrnl_a", "close"});
    reset();
    check(port.readBlob(kKeyA, buf, sizeof buf, &len) == ReadStatus::NotFound, "read/no_namespace", "NotFound");
    expectLog("read/no_namespace", {"open ng_ota ro"});
  }
}

// ---- 2: the writer through the adapter --------------------------------------

typedef std::unique_ptr<Journal> JournalPtr;

static JournalPtr load(EspNvsJournalStore& port) {
  JournalPtr j(new Journal());
  loadJournal(port, j.get());
  return j;
}

static void testEndToEnd() {
  EspNvsJournalStore port;
  const Record r = baselineR();
  Record i1 = r;
  i1.record_seq = 1;
  i1.life_flags = kLifeInitIncomplete;
  Record i2 = i1;
  i2.record_seq = 2;
  i2.life_flags = 0;
  {
    reset();  // a fresh NVS: no ng_ota namespace
    JournalPtr j = load(port);
    check(j->sel.rule == Rule::S10, "e2e/absent", "S10");
    g.log.clear();
    const WriteResult w = writeBaselineI1(port, j.get(), r);
    check(w.outcome == Durability::Durable && w.basis == Basis::W4 && w.target == Holder::A, "e2e/i1", "DURABLE by W4 on jrnl_a");
    expectLog("e2e/i1", {"open ng_ota rw", "set jrnl_a 752", "commit", "close", "open ng_ota ro", "get jrnl_a", "close"});
    check(storedIs(kKeyA, enc(i1)) && !stored(kKeyB), "e2e/i1", "jrnl_a = I1, jrnl_b absent");
    g.log.clear();
    const WriteResult w2 = completeI2(port, j.get());
    check(w2.outcome == Durability::Durable && w2.basis == Basis::W4 && w2.target == Holder::B, "e2e/i2", "DURABLE on jrnl_b");
    expectLog("e2e/i2", {"open ng_ota rw", "set jrnl_b 752", "commit", "close", "open ng_ota ro", "get jrnl_b", "close"});
    check(storedIs(kKeyB, enc(i2)), "e2e/i2", "jrnl_b = I2 image");
    Record t = i2;
    t.assoc_grant_rev = 10;
    const WriteResult w3 = writeTransition(port, j.get(), t);
    check(w3.outcome == Durability::Durable && w3.target == Holder::A, "e2e/t", "DURABLE on jrnl_a");
    t.record_seq = 3;
    check(storedIs(kKeyA, enc(t)), "e2e/t", "jrnl_a = record_seq 3");
    JournalPtr rb = load(port);
    check(rb->sel.rule == Rule::S5 && rb->sel.holder == Holder::A && rb->key[0].rec.assoc_grant_rev == 10, "e2e/reboot",
          "S5 on jrnl_a");
    check(g.misuse == 0 && g.openHandles() == 0, "e2e", "handles closed");
  }
  // Faults through the real adapter.
  struct F {
    const char* name;
    esp_err_t setErr;
    bool effect;
    esp_err_t commitErr;
    Durability want;
  };
  const F faults[] = {
      {"set_remove_failed_written", ESP_ERR_NVS_REMOVE_FAILED, true, ESP_OK, Durability::Durable},
      {"set_no_space", ESP_ERR_NVS_NOT_ENOUGH_SPACE, false, ESP_OK, Durability::DefiniteNotWritten},
      {"commit_err_written", ESP_OK, false, ESP_FAIL, Durability::Durable},
  };
  for (const F& f : faults) {
    reset();
    const std::string id = std::string("e2e/") + f.name;
    JournalPtr j = load(port);
    g.setErr = f.setErr;
    g.setErrWithEffect = f.effect;
    g.commitErr = f.commitErr;
    g.log.clear();
    const WriteResult w = writeBaselineI1(port, j.get(), r);
    check(w.outcome == f.want && w.basis == Basis::W5, id, std::string("got ") + durabilityName(w.outcome) + "/" + basisName(w.basis));
    const bool written = f.want == Durability::Durable;
    check(written ? storedIs(kKeyA, enc(i1)) : !stored(kKeyA), id, "NVS content");
    check(g.openHandles() == 0 && g.liveIters() == 0 && g.misuse == 0, id, "handles closed, iterators released");
  }
  // A key of another type (A-6) reads READ_ERROR: S1, nothing is ever written.
  {
    reset();
    g.namespaces.push_back(kNamespace);
    g.items.push_back(Item{kNamespace, kKeyB, NVS_TYPE_U8, Bytes(1, 7)});
    JournalPtr j = load(port);
    check(j->sel.rule == Rule::S1 && j->blocked, "e2e/wrong_type", "S1, blocked");
    g.log.clear();
    const WriteResult w = writeBaselineI1(port, j.get(), r);
    check(w.basis == Basis::Refused && g.log.empty(), "e2e/wrong_type", "refused before any NVS call");
  }
}

int main() {
  testWriteBlob();
  testEndToEnd();
  std::printf("journal NVS write port: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
