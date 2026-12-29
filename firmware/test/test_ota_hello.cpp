// Host test: the session hello (src/ota/ota_hello.cpp): journalView over the
// real journal loader and derived state, encode() against the accepted v1
// codec and the contract's own examples, and the connect/retry/refresh
// Scheduler.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_ota_hello.cpp
//       src/ota/ota_hello.cpp src/ota/ota_session.cpp src/ota/journal_state.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t [corpus]
// With a path argument it also writes every hello it built, one per line,
// for the Hub codec cross-check (test/session_e2e.py --corpus).
//
// Expectations come from the contract: §4.5.1 examples (doc.hello.idle /
// doc.hello.txn in test/vectors/ota_protocol_v1.txt, with this build's
// executor `absent` and no running identity), §4.5.1 conditional rules,
// §7.4 derived states, §4.5.1 "Sending" and §5.9 timing.
//
// Sections: 1. contract examples; 2. journal states through journalView;
// 3. fail closed; 4. scheduler timeline; 5. hello_seq exhaustion.
//
// Exit status: 0 all checks passed, 1 a check failed.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_record.h"
#include "ota/journal_state.h"
#include "ota/journal_write.h"
#include "ota/ota_hello.h"
#include "ota/protocol_v1.h"

using namespace OtaCodes;
using namespace OtaJournal;
using OtaHello::Evidence;
using OtaHello::JournalView;
using OtaHello::Reason;
using OtaHello::Scheduler;
typedef OtaSession::State SState;  // OtaJournal has a State too
typedef std::vector<uint8_t> Bytes;

namespace OtaHello {
struct SchedulerTestProbe {
  static void setSeq(Scheduler& s, uint32_t v) { s.seq_ = v; }
};
}  // namespace OtaHello

static int failures = 0;
static int checks = 0;
static FILE* g_corpus = nullptr;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

static OtaProtocol::Parsed g_scratch, g_p;  // ~3.6 KiB each: static
static char g_buf[OtaHello::kHelloCap + 64];

static void unhex(const char* s, uint8_t* out, size_t n) {
  for (size_t i = 0; i < n; ++i) {
    unsigned v;
    std::sscanf(s + 2 * i, "%2x", &v);
    out[i] = static_cast<uint8_t>(v);
  }
}

static Session exampleSession() {
  Session s;
  std::memset(&s, 0, sizeof s);
  unhex("3c71bf", s.conn.node_id, 3);
  unhex("9f2c4e1a7b3d5f6081a2b3c4d5e6f708", s.conn.boot_id, 16);
  s.conn.conn_seq = 1;
  unhex("5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f", s.conn.session_nonce, 16);
  return s;
}

static Evidence exampleEvidence() {
  Evidence e;
  std::memset(&e, 0, sizeof e);
  e.reset_reason = "poweron";
  e.uptime_s = 22;
  e.provisioned = true;
  e.has_cfg = true;
  e.cfg_generation = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
  e.cfg_version = 1793600000u;
  e.running_slot = kRunningOta0;
  e.img_state = kOtaValid;
  e.fw_version = "0.1.0";
  e.fw_build_hash = "859c94d";
  JournalView& j = e.journal;
  j.state = JournalState::Idle;
  j.mark_present = true;
  j.mark = 4;
  j.assoc = true;
  unhex("7c2e9a41d05b38f6e1a2c3d4b5f60718", j.assoc_generation, 16);
  j.assoc_ordinal = 3;
  j.assoc_grant_rev = 12;
  unhex("1a2b3c4d5e6f708192a3b4c5d6e7f809", j.baseline_id, 16);
  return e;
}

static std::string encodeStr(const Session& s, uint32_t seq, Reason r, const uint8_t* c, const Evidence& e) {
  const size_t n = OtaHello::encode(s, seq, r, c, e, g_buf, sizeof g_buf, g_scratch);
  std::string out(g_buf, n);
  if (n && g_corpus) std::fprintf(g_corpus, "%s\n", out.c_str());
  return out;
}

// The contract example with this build's two differences applied: executor
// `absent` (§0.5 item 9) and no running identity (not computed, §10.3).
static std::string thisBuild(std::string doc) {
  const std::string fake = "\"executor\":\"test_fake\"";
  doc.replace(doc.find(fake), fake.size(), "\"executor\":\"absent\"");
  const std::string sha = "\"app_sha256\":\"a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b\",";
  doc.erase(doc.find(sha), sha.size());
  const std::string len = ",\"image_len\":1055952";
  doc.erase(doc.find(len), len.size());
  return doc;
}

// ---- 1. contract examples ---------------------------------------------------------------

static void testExamples() {
  const std::string idleDoc =
      "{\"assoc\":{\"baseline_id\":\"bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809\",\"generation_ordinal\":3,\"grant_rev\":12,"
      "\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"},\"boot_id\":\"9f2c4e1a7b3d5f6081a2b3c4d5e6f708\","
      "\"cfg\":{\"config_version\":1793600000,\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"},"
      "\"challenge\":\"e3b0c44298fc1c149afbf4c8996fb924\",\"conn_seq\":1,\"executor\":\"test_fake\",\"hello_seq\":2,"
      "\"journal\":{\"op_seq_mark\":4,\"state\":\"idle\"},\"msg\":\"hello\",\"node_id\":\"3c71bf\",\"provisioned\":true,"
      "\"reason\":\"retry\",\"reset_reason\":\"poweron\",\"running\":{\"app_sha256\":"
      "\"a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b\",\"fw_build_hash\":\"859c94d\","
      "\"fw_version\":\"0.1.0\",\"image_len\":1055952,\"img_state\":\"valid\",\"slot\":\"ota_0\"},"
      "\"session_nonce\":\"5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f\",\"session_v\":1,\"supports\":{\"journal_r\":[1],"
      "\"journal_w\":[1],\"ota\":[1],\"session\":[1]},\"uptime_s\":22}";
  uint8_t c[16];
  unhex("e3b0c44298fc1c149afbf4c8996fb924", c, 16);
  const Session s = exampleSession();
  Evidence e = exampleEvidence();
  check(encodeStr(s, 2, Reason::Retry, c, e) == thisBuild(idleDoc), "example/idle",
        "doc.hello.idle reproduced byte for byte (executor absent, no running identity)");

  const std::string txnDoc =
      "{\"assoc\":{\"baseline_id\":\"bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809\",\"generation_ordinal\":3,\"grant_rev\":12,"
      "\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"},\"boot_id\":\"9f2c4e1a7b3d5f6081a2b3c4d5e6f708\","
      "\"cfg\":{\"config_version\":1793600000,\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"},"
      "\"challenge\":\"e3b0c44298fc1c149afbf4c8996fb924\",\"conn_seq\":1,\"executor\":\"test_fake\",\"hello_seq\":3,"
      "\"journal\":{\"command_id\":\"cmd_5a1b2c3d4e5f6071\",\"op_seq\":5,\"op_seq_mark\":5,\"pending\":[],"
      "\"phase\":\"admit_requested\",\"state\":\"active\"},\"msg\":\"hello\",\"node_id\":\"3c71bf\",\"provisioned\":true,"
      "\"reason\":\"refresh\",\"reset_reason\":\"poweron\",\"running\":{\"app_sha256\":"
      "\"a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b\",\"fw_build_hash\":\"859c94d\","
      "\"fw_version\":\"0.1.0\",\"image_len\":1055952,\"img_state\":\"valid\",\"slot\":\"ota_0\"},"
      "\"session_nonce\":\"5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f\",\"session_v\":1,\"supports\":{\"journal_r\":[1],"
      "\"journal_w\":[1],\"ota\":[1],\"session\":[1]},\"uptime_s\":341}";
  e.uptime_s = 341;
  e.journal.state = JournalState::Active;
  e.journal.mark = 5;
  e.journal.txn = true;
  unhex("5a1b2c3d4e5f6071", e.journal.command_id, 8);
  e.journal.op_seq = 5;
  e.journal.phase = kPhaseAdmitRequested;
  check(encodeStr(s, 3, Reason::Refresh, c, e) == thisBuild(txnDoc), "example/txn",
        "doc.hello.txn reproduced byte for byte");

  // connect: no challenge yet; no cfg on an unprovisioned node.
  Evidence u = exampleEvidence();
  u.provisioned = false;
  u.has_cfg = false;
  const std::string h = encodeStr(s, 1, Reason::Connect, nullptr, u);
  check(!h.empty() && h.find("\"challenge\"") == std::string::npos && h.find("\"cfg\"") == std::string::npos &&
            h.find("\"reason\":\"connect\"") != std::string::npos && h.find("\"provisioned\":false") != std::string::npos,
        "example/connect", "connect hello: no challenge, no cfg when none is stored");
  u.uptime_s = 0xFFFFFFFFu;
  check(encodeStr(s, 1, Reason::Connect, nullptr, u).find("\"uptime_s\":2147483647") != std::string::npos,
        "example/uptime_sat", "uptime saturates at u31");
}

// ---- 2. journal states through journalView (real loader and derived state) -------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}
template <size_t N>
static void label(uint8_t (&dst)[N], const char* s) {
  std::memset(dst, 0, N);
  std::memcpy(dst, s, std::strlen(s));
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
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
}

static void ev(EventSlot& s, uint8_t kind, int bootSeed) {
  std::memset(&s, 0, sizeof s);
  s.kind = kind;
  pat(s.event_boot_id, bootSeed);
  pat(s.payload_sha256, 40 + kind);
}

static Record txn(uint8_t phase) {
  Record r;
  idle(r);
  r.hw_op_seq = 5;
  r.phase = phase;
  pat(r.txn_generation, 1);
  r.txn_ordinal = 3;
  pat(r.command_id, 10);
  r.op_seq = 5;
  pat(r.fingerprint, 11);
  pat(r.admission_nonce, 13);
  pat(r.session_nonce, 14);
  pat(r.admit_boot_id, 15);
  pat(r.artifact_sha256, 16);
  r.artifact_size = 1100000;
  label(r.target_version, "0.4.0-alpha.3");
  label(r.target_build_hash, "859c94d");
  r.source_slot.subtype = kSubtypeOta0;
  r.source_slot.offset = kOta0Offset;
  r.dest_slot.subtype = kSubtypeOta1;
  r.dest_slot.offset = kOta1Offset;
  pat(r.source_sha256, 3);
  r.source_len = 1055952;
  label(r.source_version, "0.4.0-alpha.2");
  label(r.source_build_hash, "a937489-dirty");
  r.snap_seq0 = 1;
  r.snap_state0 = kOtaValid;
  r.snap_flags = kSnapIntact0 | kSnapBlank1 | kSnapPredSector;
  r.pred_seq = 2;
  if (phase >= kPhaseAuthorized) {
    pat(r.admission_id, 12);
    ev(r.slots[0], kKindAccepted, 15);
  }
  if (phase >= kPhaseSelected) ev(r.slots[1], kKindInstalled, 15);
  if (phase == kPhaseTrial) pat(r.trial_boot_id, 20);
  r.record_seq = 6;
  return r;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  if (encode(r, b.data()) != Check::Ok) {
    std::printf("SETUP: record encode failed\n");
    std::exit(2);
  }
  return b;
}

struct FakeReader : JournalReader {
  bool present[2] = {false, false};
  bool readErr[2] = {false, false};
  Bytes val[2];
  virtual ~FakeReader() {}
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = std::strcmp(key, kKeyA) == 0 ? 0 : std::strcmp(key, kKeyB) == 0 ? 1 : -1;
    if (i < 0 || !present[i]) return ReadStatus::NotFound;
    if (readErr[i] || val[i].size() > cap) return ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
};

// A normal selection (§7.4 S5): `r` in jrnl_a, an older idle copy in jrnl_b.
static void normal(FakeReader& rd, const Record& r) {
  Record older;
  idle(older);
  older.record_seq = r.record_seq - 1;
  rd.present[0] = rd.present[1] = true;
  rd.val[0] = enc(r);
  rd.val[1] = enc(older);
}

static RunningEvidence runOta0() {
  RunningEvidence r;
  std::memset(&r, 0, sizeof r);
  r.slot = kRunningOta0;
  r.img_state = kOtaValid;
  r.identity_known = false;
  return r;
}

static std::unique_ptr<Journal> load(FakeReader& rd) {
  std::unique_ptr<Journal> j(new Journal());
  loadJournal(rd, j.get());
  return j;
}

// journalView + encode for one journal; checks state token, variant and the
// §4.5.1 presence rules through the codec, and returns the hello.
static std::string viaJournal(const std::string& id, FakeReader& rd, const RunningEvidence& run,
                              const char* wantState, bool wantAssoc, bool wantTxn) {
  std::unique_ptr<Journal> j = load(rd);
  Evidence e = exampleEvidence();
  OtaHello::journalView(*j, run, &e.journal);
  const std::string h = encodeStr(exampleSession(), 1, Reason::Connect, nullptr, e);
  check(!h.empty(), id + "/encoded", "the hello encodes and passes the codec");
  if (h.empty()) return h;
  OtaProtocol::parse(OtaProtocol::Channel::Hello, h.data(), h.size(), g_p);
  const char* s;
  size_t n;
  check(g_p.getString("journal.state", s, n) && std::string(s, n) == wantState, id + "/state",
        std::string("journal.state ") + wantState);
  check((g_p.find("assoc.node_generation") >= 0) == wantAssoc, id + "/assoc", "assoc.* iff a record is selected");
  check(std::string(g_p.variant) == (wantTxn ? "txn" : "idle"), id + "/variant", wantTxn ? "txn" : "idle");
  return h;
}

static void testJournal() {
  const RunningEvidence run = runOta0();
  {
    FakeReader rd;
    const std::string h = viaJournal("j/absent", rd, run, "absent", false, false);
    check(h.find("op_seq_mark") == std::string::npos, "j/absent/mark", "no mark");
  }
  {
    FakeReader rd;
    Record r;
    idle(r);
    r.record_seq = 3;
    normal(rd, r);
    const std::string h = viaJournal("j/idle", rd, run, "idle", true, false);
    check(h.find("\"op_seq_mark\":4") != std::string::npos && h.find("\"grant_rev\":9") != std::string::npos &&
              h.find("\"generation_ordinal\":3") != std::string::npos,
          "j/idle/fields", "mark, grant_rev and ordinal from the selected record");
    RunningEvidence other = run;
    other.slot = kRunningOta1;  // §7.4 D5: the running slot differs
    viaJournal("j/external_change", rd, other, "external_change", true, false);
    RunningEvidence notValid = run;
    notValid.img_state = kOtaPendingVerify;
    viaJournal("j/not_valid", rd, notValid, "external_change", true, false);
  }
  {
    FakeReader rd;
    normal(rd, txn(kPhaseAdmitRequested));
    const std::string h = viaJournal("j/admit", rd, run, "active", true, true);
    check(h.find("\"pending\":[]") != std::string::npos && h.find("\"phase\":\"admit_requested\"") != std::string::npos &&
              h.find("\"op_seq_mark\":5") != std::string::npos,
          "j/admit/fields", "admit_requested with pending [] and its mark");
  }
  {
    FakeReader rd;
    normal(rd, txn(kPhaseTrial));
    const std::string h = viaJournal("j/trial", rd, run, "active", true, true);
    check(h.find("\"pending\":[1,2]") != std::string::npos, "j/trial/pending", "present slots 1, 2 pending");
  }
  {
    FakeReader rd;
    Record r = txn(kPhaseVerified);
    r.entry_phase = r.phase;
    r.phase = kPhaseUnresolved;
    r.unres_reason = kUnresSwitchAmbiguous;
    normal(rd, r);
    const std::string h = viaJournal("j/unresolved", rd, run, "unresolved", true, true);
    check(h.find("\"problem\":\"switch_ambiguous\"") != std::string::npos, "j/unresolved/problem", "problem token");
  }
  {
    FakeReader rd;
    Record r;
    idle(r);
    r.record_seq = 3;
    r.life_flags = kLifeProtocolError;
    normal(rd, r);
    viaJournal("j/protocol_error", rd, run, "protocol_error", true, false);
  }
  {
    // §7.4 S9: one usable copy is `degraded`, a lower bound; with a
    // transaction the txn variant (the codec allows it for degraded).
    FakeReader rd;
    Record r;
    idle(r);
    rd.present[0] = true;
    rd.val[0] = enc(r);
    viaJournal("j/degraded_idle", rd, run, "degraded", true, false);
    FakeReader rt;
    rt.present[0] = true;
    rt.val[0] = enc(txn(kPhaseTrial));
    viaJournal("j/degraded_txn", rt, run, "degraded", true, true);
  }
  {
    FakeReader rd;
    Record r;
    idle(r);
    r.record_seq = 1;
    r.life_flags = kLifeInitIncomplete;
    rd.present[0] = true;
    rd.val[0] = enc(r);
    viaJournal("j/initializing", rd, run, "initializing", true, false);
  }
  {
    FakeReader rd;
    rd.present[0] = true;
    rd.val[0] = Bytes(12, 0x33);  // BAD
    const std::string h = viaJournal("j/corrupt", rd, run, "corrupt", false, false);
    check(h.find("op_seq_mark") == std::string::npos, "j/corrupt/mark", "no mark for corrupt");
  }
  {
    FakeReader rd;
    rd.present[0] = true;
    rd.readErr[0] = true;
    viaJournal("j/read_error", rd, run, "read_error", false, false);
  }
  {
    FakeReader rd;
    Record r;
    idle(r);
    r.record_seq = 0xFFFFFFF0u;  // §4.2.4: idle above the reserve
    normal(rd, r);
    viaJournal("j/exhausted", rd, run, "exhausted", true, false);
  }
}

// ---- 3. fail closed ---------------------------------------------------------------------

static void testFailClosed() {
  const Session s = exampleSession();
  struct Bad {
    const char* id;
    void (*mut)(Evidence&);
  } bad[] = {
      {"slot_unknown", [](Evidence& e) { e.running_slot = kRunningSlotUnknown; }},
      {"img_other", [](Evidence& e) { e.img_state = kOtaOther; }},
      {"img_zero", [](Evidence& e) { e.img_state = 0; }},
      {"reset_null", [](Evidence& e) { e.reset_reason = nullptr; }},
      {"reset_bad", [](Evidence& e) { e.reset_reason = "reboot"; }},
      {"version_bad", [](Evidence& e) { e.fw_version = "0.1.0 beta"; }},
      {"build_null", [](Evidence& e) { e.fw_build_hash = nullptr; }},
      {"cfg_gen_bad", [](Evidence& e) { e.cfg_generation = "gen_XYZ"; }},
      {"cfg_gen_null", [](Evidence& e) { e.cfg_generation = nullptr; }},
      {"cfg_version_zero", [](Evidence& e) { e.cfg_version = 0; }},
      {"assoc_gen_zero", [](Evidence& e) { std::memset(e.journal.assoc_generation, 0, 16); }},
      {"assoc_ordinal_zero", [](Evidence& e) { e.journal.assoc_ordinal = 0; }},
      {"assoc_without_record", [](Evidence& e) { e.journal.state = JournalState::Absent; e.journal.mark_present = false; }},
      {"no_assoc_selected", [](Evidence& e) { e.journal.assoc = false; }},
      {"mark_missing", [](Evidence& e) { e.journal.mark_present = false; }},
      {"problem_wrong_state", [](Evidence& e) { e.journal.problem = 1; }},
      {"txn_in_idle", [](Evidence& e) { e.journal.txn = true; e.journal.phase = kPhaseTrial; e.journal.op_seq = 5; pat(e.journal.command_id, 10); }},
  };
  for (size_t i = 0; i < sizeof bad / sizeof bad[0]; ++i) {
    Evidence e = exampleEvidence();
    bad[i].mut(e);
    check(OtaHello::encode(s, 1, Reason::Connect, nullptr, e, g_buf, sizeof g_buf, g_scratch) == 0,
          std::string("fail/") + bad[i].id, "not reportable truthfully: no hello");
  }
  Evidence e = exampleEvidence();
  check(OtaHello::encode(s, 0, Reason::Connect, nullptr, e, g_buf, sizeof g_buf, g_scratch) == 0, "fail/hello_seq0",
        "hello_seq 0 is not pos31");
  Session dead = s;
  dead.conn.conn_seq = 0;
  check(OtaHello::encode(dead, 1, Reason::Connect, nullptr, e, g_buf, sizeof g_buf, g_scratch) == 0, "fail/conn0",
        "no live connection (conn_seq 0): no hello");
  Session zero = s;
  std::memset(zero.conn.session_nonce, 0, 16);
  check(OtaHello::encode(zero, 1, Reason::Connect, nullptr, e, g_buf, sizeof g_buf, g_scratch) == 0, "fail/nonce0",
        "an all-zero nonce: no hello");
  check(OtaHello::encode(s, 1, Reason::Connect, nullptr, e, g_buf, 100, g_scratch) == 0, "fail/cap",
        "does not fit: nothing");
}

// ---- 4. scheduler -----------------------------------------------------------------------

static void testScheduler() {
  Scheduler sc;
  Reason r;
  check(!sc.due(SState::HelloWait, 0, &r), "sched/none", "nothing without a tracked connection");
  sc.track(1, 1000);
  check(sc.due(SState::HelloWait, 1000, &r) && r == Reason::Connect, "sched/connect", "connect at once");
  uint32_t seq = 0;
  check(sc.nextSeq(&seq) && seq == 1, "sched/seq1", "hello_seq 1");
  sc.sent(r, SState::HelloWait, 1000);
  // retry: 15 s, then 30 s, then 60 s, then 60 s.
  const uint32_t gaps[] = {15000, 30000, 60000, 60000};
  uint32_t t = 1000;
  for (size_t i = 0; i < 4; ++i) {
    check(!sc.due(SState::HelloWait, t + gaps[i] - 1, &r), "sched/early" + std::to_string(i), "not before the interval");
    t += gaps[i];
    check(sc.due(SState::HelloWait, t, &r) && r == Reason::Retry, "sched/retry" + std::to_string(i), "retry");
    sc.nextSeq(&seq);
    sc.sent(r, SState::HelloWait, t);
  }
  check(sc.nextSeq(&seq) && seq == 6, "sched/seq6", "hello_seq counts per hello");
  // A challenge: retry at once, backoff continues.
  sc.onChallenge();
  check(sc.due(SState::HelloWait, t + 1, &r) && r == Reason::Retry, "sched/challenge", "retry at once");
  sc.sent(r, SState::HelloWait, t + 1);
  t += 1;
  // An active grant: no hello now, refresh after 300 s.
  check(!sc.due(SState::Granted, t + 5, &r), "sched/granted_quiet", "a grant answered: nothing now");
  check(!sc.due(SState::Granted, t + 5 + 299999, &r), "sched/granted_early", "not before 300 s");
  check(sc.due(SState::Granted, t + 5 + 300000, &r) && r == Reason::Refresh, "sched/refresh", "refresh at 300 s");
  sc.sent(r, SState::Granted, t + 5 + 300000);
  t += 5 + 300000;
  check(sc.due(SState::Fenced, t + 300000, &r) && r == Reason::Refresh, "sched/fenced", "FENCED (active) refreshes too");
  sc.sent(r, SState::Fenced, t + 300000);
  t += 300000;
  // The grant is revoked (BLOCKED): back to retry, starting at 15 s.
  check(!sc.due(SState::Blocked, t + 10, &r), "sched/blocked_switch", "mode change: nothing now");
  check(sc.due(SState::Blocked, t + 10 + 15000, &r) && r == Reason::Retry, "sched/blocked_retry", "retry after 15 s");
  check(!sc.due(SState::Disconnected, t + 10 + 15000, &r), "sched/disconnected", "never without a live session");
  // A new connection starts over.
  sc.track(2, t + 20000);
  check(sc.due(SState::HelloWait, t + 20000, &r) && r == Reason::Connect && sc.nextSeq(&seq) && seq == 1,
        "sched/new_conn", "new connection: connect, hello_seq 1");
  sc.onChallenge();
  sc.track(3, t + 20001);
  check(sc.due(SState::HelloWait, t + 20001, &r) && r == Reason::Connect, "sched/challenge_not_carried",
        "a challenge request does not carry over to another connection");
  sc.sent(r, SState::HelloWait, t + 20001);
  sc.track(0, t + 20002);
  check(!sc.due(SState::HelloWait, t + 99999999u, &r), "sched/stopped", "no connection: nothing");
  // failed(): held for 15 s, then due again, nothing counted.
  Scheduler f;
  f.track(7, 0);
  f.failed(0);
  check(!f.due(SState::HelloWait, 14999, &r), "sched/held", "held after a failure");
  check(f.due(SState::HelloWait, 15000, &r) && r == Reason::Connect && f.nextSeq(&seq) && seq == 1, "sched/after_hold",
        "connect again, hello_seq not consumed");
  // Wrap-safe clock.
  Scheduler w;
  w.track(1, 0xFFFFF000u);
  w.sent(Reason::Connect, SState::HelloWait, 0xFFFFF000u);
  check(!w.due(SState::HelloWait, 0x00000100u, &r), "sched/wrap_early", "wrap: 4352 ms is not 15 s");
  check(w.due(SState::HelloWait, 0xFFFFF000u + 15000u, &r), "sched/wrap_due", "wrap: due after 15 s");
}

// ---- 5. hello_seq exhaustion ----------------------------------------------------------

static void testExhaustion() {
  Scheduler sc;
  Reason r;
  uint32_t seq = 0;
  sc.track(1, 0);
  OtaHello::SchedulerTestProbe::setSeq(sc, 0x7FFFFFFEu);
  check(sc.due(SState::HelloWait, 0, &r) && sc.nextSeq(&seq) && seq == 0x7FFFFFFFu, "exh/last", "the last pos31 value");
  sc.sent(r, SState::HelloWait, 0);
  check(sc.exhausted() && !sc.nextSeq(&seq) && !sc.due(SState::HelloWait, 99999999u, &r), "exh/stop",
        "exhausted: nothing further");
  sc.track(2, 0);
  check(sc.exhausted() && !sc.due(SState::HelloWait, 0, &r), "exh/sticky", "sticky across connections (the boot)");
}

int main(int argc, char** argv) {
  if (argc > 1) g_corpus = std::fopen(argv[1], "w");
  testExamples();
  testJournal();
  testFailClosed();
  testScheduler();
  testExhaustion();
  if (g_corpus) std::fclose(g_corpus);
  std::printf("ota hello: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
