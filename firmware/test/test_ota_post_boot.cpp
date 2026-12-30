// Host test: Post-Boot Validation, Confirmation and Recovery
// (docs/OTA_POST_BOOT_RECOVERY.md), across simulated boots.
//
// The accepted execution harness (test/test_ota_execution.cpp: World, the
// fake NVS store that fails / tears, the codec helpers) installs and selects
// a candidate with the real Core and the real executor adapter. Every boot
// after that is modelled as on the device:
//   * the pinned bootloader runs over the shim's flash
//     (IdfShim::bootloaderBoot: PENDING_VERIFY -> ABORTED, NEW ->
//     PENDING_VERIFY, the load fallback, set_actual_ota_seq);
//   * a NEW Core loads the journal from the same store (begin), then the
//     owner's order: recoverEarly() before MQTT, setBoot() + the first
//     service() at the first CONNACK (before any hello), validate() every
//     loop pass whatever the connectivity;
//   * the REAL ESP32 trial controls (src/ota/ota_boot_esp.cpp) over the
//     shim's esp_ota_mark_app_valid_cancel_rollback /
//     esp_ota_mark_app_invalid_rollback_and_reboot /
//     esp_ota_check_rollback_is_possible / esp_ota_get_state_partition,
//     modelled on the pinned esp_ota_ops.c (they rewrite the ACTIVE entry).
// Faults are injected at the real boundaries: each journal write (fail /
// torn), each otadata rewrite (error, lost, erase-only cut, error after the
// write), the image load, the otadata read, and a power cut (a reboot)
// before and after each of them. Expectations come from the contract
// (§8.1 T08-T10, §9.1-§9.5, §4.5.7, §7.5, §7.6), not from the code.
//
// Run: scripts/ci/run-firmware-host-tests.sh (C++17 and C++11 + ASan/UBSan).
#define NG_OTA_EXEC_TEST_NO_MAIN 1
#pragma GCC diagnostic ignored "-Wunused-function"  // the execution suite's own cases are not run here
#include "test_ota_execution.cpp"

#include <map>

#include "ota/ota_boot_esp.h"
#include "ota/post_boot.h"
#include "ota/restart_budget.h"

using OtaPostBoot::Row;

namespace {

const char kSrcVer[] = "0.4.0", kSrcBuild[] = "a937489";
const uint8_t kResetSw = 3;  // §4.2.3 reset_reason "sw"

uint32_t g_pbClock = 0;  // the owner's millis(): restarts at every boot
uint32_t pbClock() { return g_pbClock; }
// The owner's local application readiness (PB-2): the configuration is
// stored, loaded and its runtime started. Reset to ready at every boot.
bool g_pbReady = true;
bool pbReady() { return g_pbReady; }

// A node after T06 (SELECTED + `installed`, otadata {2, NEW}), or after T04
// only (select = false), whose boots are modelled as above.
struct PB : World {
  int seed = 60;
  bool connected = false;
  int bootIndex = 0;
  Step early = {StepEffect::None, nullptr, nullptr};
  Step first = {StepEffect::None, nullptr, nullptr};
  std::string ver, build;

  explicit PB(bool select = true) : World() {
    if (!authorize()) setupFail("authorize");
    if (run().effect != StepEffect::Written) setupFail("T04");
    if (select && run().effect != StepEffect::Written) setupFail("T06");
  }
  // A power cut / restart: bootloader, new Core, the pre-MQTT steps.
  void boot() {
    ++bootIndex;
    IdfShim::bootloaderBoot();
    g_pbClock = 500;
    connected = false;
    std::memset(&s, 0, sizeof s);  // no MQTT yet
    observe();
    if (IdfShim::dev().otadata_read_fail) {
      ev.otadata.read_ok = false;
      std::memset(ev.otadata.entry, 0, sizeof ev.otadata.entry);
    }
    const bool candidate = IdfShim::dev().running == 1 && IdfShim::slot(1, static_cast<uint32_t>(img.size())) == img;
    ver = candidate ? kVer : kSrcVer;
    build = candidate ? kBuild : kSrcBuild;
    core.reset(new Core(st, rng));
    core->bindExecutor(&xfer(), coreClock);
    g_pbReady = true;
    core->bindBoot(&OtaBootEsp::control(ev.running), pbClock, ver.c_str(), build.c_str(), pbReady);
    Step b;
    core->begin(&b);
    early = core->recoverEarly(ev.running, ev.otadata);
  }
  // The first CONNACK of the boot: the boot_id (D-13) and the first service()
  // before the first hello; the Hub's grant echoing this connection.
  void connect() {
    s = session();
    pat(s.conn.boot_id, seed + bootIndex);
    std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
    observe();
    if (IdfShim::dev().otadata_read_fail) {
      ev.otadata.read_ok = false;
      std::memset(ev.otadata.entry, 0, sizeof ev.otadata.entry);
    }
    core->setBoot(s.conn.boot_id, ev.running, ev.otadata, kResetSw);
    first = core->service(s, g_pbClock);
    connected = true;
  }
  Step validate() { return core->validate(s, g_pbClock); }
  // Final receipts for every present slot of the record now, then service().
  Step receipts() {
    const Record* r = rec();
    const Step none = {StepEffect::None, nullptr, nullptr};
    if (r == nullptr || r->phase == OtaCodes::kPhaseNone) return none;
    for (int i = 0; i < 3; ++i) {
      if (r->slots[i].kind == OtaCodes::kKindEmpty) continue;
      const OtaCore::Receipt x = core->onReceipt(cmd(receiptMsg(*r, i)), s);
      if (x.kind == OtaCore::Receipt::Final) {
        std::memcpy(s.receipts.command_id, x.command_id, 8);
        s.receipts.final_mask = static_cast<uint8_t>(s.receipts.final_mask | 1u << i);
      }
    }
    return core->service(s, g_pbClock);
  }
  OtadataEntry entry(int sector) const {
    uint8_t e[32];
    IdfShim::rawEntry(sector, e);
    return decodeOtadataEntry(e);
  }
};

bool isRow(const Step& s, const char* row) { return s.row != nullptr && std::string(s.row) == row; }
// A step's reason token, "" when none (a mutant must fail an assertion, not crash).
std::string whyOf(const Step& s) { return s.why != nullptr ? s.why : ""; }

void expectRolledBack(PB& w, const std::string& id, const char* reason, const char* dest) {
  check(w.phase() == OtaCodes::kPhaseDoneRolledBack, id, "DONE_ROLLED_BACK");
  if (w.phase() != OtaCodes::kPhaseDoneRolledBack) return;
  const std::string e = w.event(2);
  check(parsesAs(e, OtaProtocol::Kind::RolledBack) && field(e, "reason") == reason &&
            field(e, "dest_img_state") == dest && field(e, "fw_version") == kSrcVer &&
            field(e, "fw_build_hash") == kSrcBuild && field(e, "image_len") == std::to_string(kRunLen) &&
            field(e, "boot_id") == hexOf(w.s.conn.boot_id, 16),
        id + "-ev", std::string("rolled_back / ") + reason + " / " + dest + " / source identity / this boot");
  check(w.rec()->slots[1].kind == OtaCodes::kKindInstalled, id + "-e3r", "E3r: installed kept or created");
  check(IdfShim::dev().running == 0, id + "-src", "the source runs");
}

void expectUnresolved(PB& w, const std::string& id, uint8_t reason, const std::string& what) {
  check(w.phase() == OtaCodes::kPhaseUnresolved && w.rec()->unres_reason == reason &&
            w.rec()->slots[2].kind == OtaCodes::kKindEmpty,
        id, what);
}

// ---- A: success, first boot, validation, confirmation, Hub health ------------------

void testSuccess() {
  PB w;
  const std::string installed = w.event(1);
  w.boot();
  check(IdfShim::dev().running == 1 && w.entry(1).state == OtaCodes::kOtaPendingVerify, "A-1",
        "the bootloader started the candidate PENDING_VERIFY");
  check(isRow(w.early, "R-P2") && w.early.effect == StepEffect::None && w.early.why != nullptr &&
            std::string(w.early.why) == "awaits_boot_id",
        "A-2", "R-P2 decided before MQTT, its write waits for the boot_id (D-13)");
  check(w.core->validationPending(), "A-3", "the running image awaits validation");
  for (int i = 0; i < 50; ++i) {
    g_pbClock += 1000;
    w.validate();
  }
  check(IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 0 && w.phase() == OtaCodes::kPhaseSelected,
        "A-4", "reaching setup()/loop() confirms nothing: no mark while MQTT is absent");
  w.connect();
  check(isRow(w.first, "R-P2") && w.first.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseTrial,
        "A-5", "T08 at the first service of the boot (before the hello)");
  check(std::memcmp(w.rec()->trial_boot_id, w.s.conn.boot_id, 16) == 0, "A-6", "trial_boot_id = this boot");
  check(w.event(1) == installed, "A-7", "installed: payload unchanged across the boot");
  w.s.grant.applied = false;  // MQTT up, the Hub has not answered the hello yet
  check(w.validate().effect == StepEffect::None && IdfShim::dev().mark_valids == 0, "A-8",
        "no grant echoing this connection: health not reached, no mark");
  w.s.grant.applied = true;
  const Step t = w.validate();
  check(isRow(t, "T09") && t.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseConfirmed, "A-9",
        "T09 CONFIRMED");
  check(IdfShim::dev().mark_valids == 1 && w.entry(1).state == OtaCodes::kOtaValid && w.entry(1).seq == 2 &&
            w.entry(0).state == OtaCodes::kOtaValid && w.entry(0).seq == 1,
        "A-10", "otadata {2, VALID} by the mark call; the other sector unchanged");
  const std::string c = w.event(2);
  check(parsesAs(c, OtaProtocol::Kind::Confirmed) && field(c, "img_state") == "valid" && field(c, "reset_reason") == "sw" &&
            field(c, "boot_id") == hexOf(w.s.conn.boot_id, 16) && field(c, "app_sha256") == w.art &&
            field(c, "image_len") == std::to_string(w.img.size()) && field(c, "fw_version") == kVer &&
            field(c, "fw_build_hash") == kBuild && field(c, "node_generation") == "gen_" + hexOf(w.rec()->txn_generation, 16),
        "A-11", "confirmed: the observing boot, its reset reason, the target identity, the transaction's generation");
  check(!w.core->validationPending(), "A-12", "validation done");
  w.core->service(w.s, g_pbClock);
  check(!w.core->healthObservationDue(g_pbClock + 65000), "A-no-receipt-health",
        "health observations wait for the confirmed final receipt");
  const uint32_t t0 = g_pbClock;
  const Step r = w.receipts();
  check(isRow(r, "T11") && r.effect == StepEffect::Written && w.phase() == 0, "A-13", "T11 retirement");
  const Record* idle = selectedRecord(w.core->journal());
  check(idle != nullptr && idle->last_outcome == OtaCodes::kOutcomeConfirmed && idle->last_running_slot == 1 &&
            hexOf(idle->last_running_sha256, 32) == w.art,
        "A-14", "tombstone confirmed, last_running = the target");
  check(!w.core->healthObservationDue(t0 + 64999) && w.core->healthObservationDue(t0 + 65000), "A-15",
        "first H3-B health observation 65 s after the confirmed event's final receipt");
  int n = 0;
  uint32_t prev = 0, last = 0;
  bool spaced = true;
  for (uint32_t ms = t0; ms <= t0 + 20 * 60000; ms += 1000)
    if (w.core->healthObservationDue(ms) && w.core->healthUptimeNew(ms / 1000)) {
      if (n > 0 && ms - prev < OtaCore::Core::kHealthEveryMs) spaced = false;
      w.core->healthObservationSent(ms, ms / 1000);
      prev = last = ms;
      ++n;
    }
  check(n == OtaCore::Core::kHealthCount && spaced && last - t0 < OtaCore::Core::kHealthWindowMs, "A-16",
        "a bounded number of observations (18), each 30 s after the previous one, inside the 600 s window");
  const int marks = IdfShim::dev().mark_valids;
  w.boot();
  w.connect();
  check(IdfShim::dev().running == 1 && !w.core->validationPending() && w.early.effect == StepEffect::None &&
            w.first.effect == StepEffect::None && IdfShim::dev().mark_valids == marks,
        "A-17", "the next boot is ordinary: no post-boot row, nothing marked");
  check(deriveState(w.core->journal(), w.ev.running).state == JournalState::Idle, "A-18",
        "idle: the running image matches last_running");
  check(!w.core->healthObservationDue(g_pbClock + 100000), "A-19", "no health observation from another boot");
  check(IdfShim::dev().set_boots == 1, "A-20", "one selection in the whole run");
}

// ---- B: health failure (deadline) and explicit guard failure -----------------------

void testHealthFailure() {
  {  // B1: TRIAL durable, the Hub never answers: T10 at the deadline -> trial_rejected
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    g_pbClock = OtaCore::Core::kTrialDeadlineMs - 1;
    check(w.validate().effect == StepEffect::None && IdfShim::dev().mark_invalids == 0, "B1-1",
          "before the deadline: waits");
    g_pbClock = OtaCore::Core::kTrialDeadlineMs;
    const Step t = w.validate();
    check(isRow(t, "T10") && t.effect == StepEffect::Restart && IdfShim::dev().restart_requested &&
              w.entry(1).state == OtaCodes::kOtaInvalid && w.phase() == OtaCodes::kPhaseTrial,
          "B1-2", "T10 at the deadline: mark invalid, no journal write, restart");
    w.boot();
    w.connect();
    check(isRow(w.first, "R-P5"), "B1-3", "R-P5");
    expectRolledBack(w, "B1-4", "trial_rejected", "invalid");
  }
  {  // B2: no MQTT at all in the candidate's boot: R-P2 never written -> rollback_unspecified
    PB w;
    w.boot();
    g_pbClock = OtaCore::Core::kTrialDeadlineMs - 1;
    check(w.validate().effect == StepEffect::None, "B2-1", "R-P2 still due: local safety waits");
    g_pbClock = OtaCore::Core::kTrialDeadlineMs + 1;
    const Step t = w.validate();
    check(isRow(t, "local_safety") && t.effect == StepEffect::Restart && w.entry(1).state == OtaCodes::kOtaInvalid,
          "B2-2", "§9.4 at the deadline: not a TRIAL of this boot -> rollback");
    w.boot();
    w.connect();
    expectRolledBack(w, "B2-3", "rollback_unspecified", "invalid");
  }
  {  // B3: a T09 guard fails (the running build's labels are not the target's): T10
    PB w;
    w.boot();
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, "9.9.9", kBuild, pbReady);
    w.connect();
    const Step t = w.validate();
    check(isRow(t, "T10") && t.why != nullptr && whyOf(t) == "labels" && t.effect == StepEffect::Restart &&
              IdfShim::dev().mark_valids == 0,
          "B3-1", "T10: labels != target; never marked valid");
    w.boot();
    w.connect();
    expectRolledBack(w, "B3-2", "trial_rejected", "invalid");
  }
}

// T08 is a restart boundary even for DEFINITE_NOT_WRITTEN (§7.7 / §8.1).
// Do not let a later service retry turn an unrecorded trial into a success.
void testTrialWriteBoundary() {
  for (const Fault fault : {Fault::FailNoEffect, Fault::TornFail}) {
    PB w;
    w.boot();
    w.st.plan.push_back(fault);
    w.connect();
    check(w.first.effect == StepEffect::Restart && w.core->halted(), "T08-stop",
          "a non-durable TRIAL requests restart immediately");
    const int writes = w.st.writes;
    for (int i = 0; i < 4; ++i) {
      g_pbClock += 20000;
      w.core->service(w.s, g_pbClock);
      w.validate();
    }
    check(w.st.writes == writes && IdfShim::dev().mark_valids == 0, "T08-no-retry",
          "no retry or confirmation in the failed trial's boot");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && IdfShim::dev().mark_valids == 0, "T08-source",
          "the next boot aborts the unconfirmed candidate");
    if (fault == Fault::FailNoEffect) expectRolledBack(w, "T08-rb", "not_confirmed", "aborted");
    else expectUnresolved(w, "T08-degraded", OtaCodes::kUnresJournalDegraded, "torn journal preserves uncertainty");
  }
  for (const Fault fault : {Fault::FailNoEffect, Fault::TornFail}) {
    PB w;
    w.boot();
    w.connect();
    w.st.plan.push_back(fault);
    const Step step = w.validate();
    check(step.effect == StepEffect::Restart && w.core->halted() && w.event(2).empty() &&
              (fault == Fault::FailNoEffect ? w.phase() == OtaCodes::kPhaseTrial : w.core->journal().blocked) &&
              w.entry(1).state == OtaCodes::kOtaValid,
          "T09-write-stop", "VALID without durable CONFIRMED restarts; no event created");
    const int writes = w.st.writes;
    w.validate();
    w.core->service(w.s, g_pbClock + 20000);
    check(w.st.writes == writes && IdfShim::dev().mark_valids == 1, "T09-no-retry",
          "no repeated mark or journal retry before reboot");
    w.boot();
    w.connect();
    if (fault == Fault::FailNoEffect)
      check(isRow(w.first, "R-P3") && w.phase() == OtaCodes::kPhaseConfirmed &&
                field(w.event(2), "boot_id") == hexOf(w.s.conn.boot_id, 16),
            "T09-recovered", "R-P3 confirms from positive evidence with the observing boot");
    else expectUnresolved(w, "T09-degraded", OtaCodes::kUnresJournalDegraded, "uncertain journal is unresolved");
  }
}

// Observe through the real adapter, perturbing only the evidence returned at
// one boundary. This separates API success from proof of the resulting state.
struct BootProbe : OtaCore::BootControl {
  OtaCore::BootControl& real;
  int fault, when, observations = 0;
  BootProbe(OtaCore::BootControl& control, int f, int at) : real(control), fault(f), when(at) {}
  void observe(RunningEvidence* run, OtadataEvidence* raw) override {
    real.observe(run, raw);
    if (++observations != when) return;
    switch (fault) {
      case 0: run->slot = 0; break;
      case 1: run->identity_known = false; break;
      case 2: run->sha256[0] ^= 1; break;
      case 3: ++run->len; break;
      case 4: run->img_state = OtaCodes::kImgError; break;
      case 5: raw->read_ok = false; break;
      case 6: putEntry(raw->entry[1], 4, when == 1 ? 1 : 2); break;
      case 7: putEntry(raw->entry[0], 5, 2); break;
      case 8: raw->entry[1][28] ^= 1; break;  // CRC
      case 9: g_pbClock = Core::kTrialDeadlineMs; break;
      case 10: run->img_state = OtaCodes::kOtaValid; break;  // API positively not pending, raw SEL(pending)
    }
  }
  bool markValid() override { return real.markValid(); }
  bool rollbackPossible() override { return real.rollbackPossible(); }
  void onRollbackHold() override { real.onRollbackHold(); }
  bool rollback() override { return real.rollback(); }
};

void testConfirmationEvidence() {
  {
    PB w;
    w.boot();
    w.connect();
    w.observe();
    Record r = *w.rec();
    using OtaPostBoot::Guard;
    using OtaPostBoot::confirmGuards;
    r.phase = OtaCodes::kPhaseSelected;
    check(confirmGuards(r, w.s.conn.boot_id, w.ev.running, w.ev.otadata, kVer, kBuild) == Guard::Phase,
          "GUARD-phase", "TRIAL required");
    r = *w.rec();
    r.trial_boot_id[0] ^= 1;
    check(confirmGuards(r, w.s.conn.boot_id, w.ev.running, w.ev.otadata, kVer, kBuild) == Guard::Boot &&
              confirmGuards(r, nullptr, w.ev.running, w.ev.otadata, kVer, kBuild) == Guard::Boot,
          "GUARD-boot", "this boot required");
    r = *w.rec();
    for (const char* version : {static_cast<const char*>(nullptr), "", "9.9.9"})
      check(confirmGuards(r, w.s.conn.boot_id, w.ev.running, w.ev.otadata, version, kBuild) == Guard::Labels,
            "GUARD-version", "target version required");
    check(confirmGuards(r, w.s.conn.boot_id, w.ev.running, w.ev.otadata, kVer, "bad") == Guard::Labels,
          "GUARD-build", "target build required");
  }
  for (int when = 1; when <= 2; ++when) {
    for (int fault = 0; fault < (when == 1 ? 11 : 9); ++fault) {
      PB w;
      w.boot();
      w.connect();
      BootProbe probe(OtaBootEsp::control(w.ev.running), fault, when);
      w.core->bindBoot(&probe, pbClock, kVer, kBuild, pbReady);
      const int writes = w.st.writes;
      const Step step = w.validate();
      const std::string id = "OBS-" + std::to_string(when) + "-" + std::to_string(fault);
      check(w.st.writes == writes && w.phase() == OtaCodes::kPhaseTrial && w.event(2).empty(), id,
            "missing or contradictory evidence never creates confirmed");
      check(IdfShim::dev().mark_valids == (when == 1 ? 0 : 1), id + "-mark",
            "pre-call guard prevents mark-valid; post-call evidence is independently checked");
      // An unread pre-call guard (H(R) unknown, API error, raw unread) is
      // neither passed nor failed: no mark either way, observed again
      // (testInconclusiveEvidence I4). A positive failure is T10.
      const bool unread = when == 1 && (fault == 1 || fault == 4 || fault == 5);
      if (unread)
        check(step.effect == StepEffect::None && !w.core->halted() && IdfShim::dev().mark_invalids == 0, id + "-wait",
              "an unread guard waits: no T10, no restart");
      else
        check(step.effect == StepEffect::Restart && w.core->halted(), id + "-restart",
              "guard failure rolls back; unproven mark-valid restarts");
    }
  }
  // A healthy transport must answer THIS connection, including the nonce.
  for (int f = 0; f < 6; ++f) {
    PB w;
    w.boot();
    w.connect();
    switch (f) {
      case 0: w.s.conn.conn_seq = 0; break;
      case 1: w.s.grant.applied = false; break;
      case 2: w.s.grant.ota_v = 0; break;
      case 3: w.s.grant.boot_id[0] ^= 1; break;
      case 4: ++w.s.grant.conn_seq; break;
      case 5: w.s.grant.session_nonce[0] ^= 1; break;
    }
    check(w.validate().effect == StepEffect::None && IdfShim::dev().mark_valids == 0,
          "HEALTH-" + std::to_string(f), "a missing or stale grant is not trial health");
  }
  // No viable source: stay pending once, with no mark and no write loop.
  PB w;
  w.boot();
  w.connect();
  IdfShim::dev().unbootable[0] = true;
  g_pbClock = Core::kTrialDeadlineMs;
  const int writes = w.st.writes;
  w.validate();
  for (int i = 0; i < 10; ++i) w.validate();
  check(w.core->counters().rollback_hold == 1 && !w.core->halted() &&
            IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 0 &&
            w.st.writes == writes && w.entry(1).state == OtaCodes::kOtaPendingVerify,
        "HOLD-source", "rollback impossible: keep pending, report once, never confirm");
}

// ---- C: H3-B health observations after a late reconnect (PB-3) --------------------

void testHealthPacing() {
  // PB-3 / finding C: an outage until late in the window. Overdue
  // observations never drain at once: one per pass, then the pacing and a
  // strictly greater uptime_s; a second one still fits the window.
  PB h;
  h.boot();
  h.connect();
  h.validate();
  h.core->service(h.s, g_pbClock);
  const uint32_t a = g_pbClock;
  h.receipts();
  const uint32_t late = a + 548000;
  int burst = 0;
  for (int pass = 0; pass < 9; ++pass)
    if (h.core->healthObservationDue(late) && h.core->healthUptimeNew(late / 1000)) {
      h.core->healthObservationSent(late, late / 1000);
      ++burst;
    }
  check(burst == 1, "C-burst", "after a reconnect late in the window: one observation, not nine of the same second");
  check(!h.core->healthObservationDue(late + 29999) && h.core->healthObservationDue(late + 30000) &&
            h.core->healthUptimeNew((late + 30000) / 1000) && !h.core->healthUptimeNew(late / 1000),
        "C-pace", "the next one 30 s after the actual publication, with a strictly greater uptime_s");
  check(!h.core->healthObservationDue(a + OtaCore::Core::kHealthWindowMs), "C-window",
        "none once the window after the final receipt is over");
  // The same second twice (a clock that did not advance) is never sent twice.
  h.core->healthObservationSent(late + 30000, (late + 30000) / 1000);
  check(!h.core->healthUptimeNew((late + 30000) / 1000) && h.core->healthUptimeNew((late + 30000) / 1000 + 1),
        "C-distinct", "an observation needs a strictly greater uptime_s than the previous one");
}

// ---- Acceptance remediation: the independent review's findings ------------------
//
// Each block reproduces the reviewer's case on the production Core and the
// real ESP trial controls (src/ota/ota_boot_esp.cpp) over the shim, and
// asserts the contract behaviour (docs/OTA_POST_BOOT_RECOVERY.md §15).

// The owner's authority barrier, sampled at the decision boundary.
struct Barrier : OtaCore::AuthorityProbe {
  bool live = true;
  int asked = 0;
  bool current(const OtaJournal::Session&) override {
    ++asked;
    return live;
  }
};

// Observations of the real controls with a fault from a given call on.
struct FaultFrom : OtaCore::BootControl {
  OtaCore::BootControl& real;
  int from, upto, fault, n = 0;
  FaultFrom(OtaCore::BootControl& c, int f, int a, int b) : real(c), from(a), upto(b), fault(f) {}
  void observe(RunningEvidence* run, OtadataEvidence* raw) override {
    real.observe(run, raw);
    ++n;
    if (n < from || (upto > 0 && n > upto)) return;
    if (fault & 1) run->img_state = OtaCodes::kImgError;
    if (fault & 2) {
      raw->read_ok = false;
      std::memset(raw->entry, 0, sizeof raw->entry);
    }
    if (fault & 4) run->img_state = OtaCodes::kImgNoEntry;
  }
  bool markValid() override { return real.markValid(); }
  bool rollbackPossible() override { return real.rollbackPossible(); }
  void onRollbackHold() override { real.onRollbackHold(); }
  bool rollback() override { return real.rollback(); }
};

void testTrialHealthPredicate() {
  // A1 (reviewer: logs/unconfigured.log): the Hub's genuine answer to a
  // hello of a node that lost its configuration is not trial health.
  const struct {
    const char* id;
    Registration reg;
    Authority auth;
    bool ready;
  } cases[] = {
      {"H-recovery-pending", Registration::RecoveryPending, Authority::Ok, true},
      {"H-unknown-registration", Registration::Unknown, Authority::Ok, true},
      {"H-removed", Registration::Removed, Authority::Ok, true},
      {"H-quarantined", Registration::Active, Authority::Quarantined, true},
      {"H-fenced", Registration::Active, Authority::FencedRegressed, true},
      {"H-config-lost", Registration::Active, Authority::Ok, false},
      {"H-config-lost-recovery-pending", Registration::RecoveryPending, Authority::Ok, false},
  };
  for (const auto& c : cases) {
    PB w;
    w.boot();
    w.connect();
    w.s.grant.registration = c.reg;
    w.s.grant.authority = c.auth;
    g_pbReady = c.ready;
    for (int i = 0; i < 20; ++i) {
      g_pbClock += 10000;
      w.validate();
    }
    check(IdfShim::dev().mark_valids == 0 && w.phase() == OtaCodes::kPhaseTrial && w.event(2).empty(),
          std::string(c.id) + "-1", "an answered hello that is not GRANTED / ready never marks valid");
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t = w.validate();
    check(isRow(t, "T10") && t.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1 &&
              IdfShim::dev().mark_valids == 0,
          std::string(c.id) + "-2", "at the deadline T10 rolls back; nothing confirmed");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "trial_rejected",
          std::string(c.id) + "-3", "the next boot observes the rollback (R-P5 trial_rejected)");
  }
  {
    // A stored fence verdict (T16 against the association) is not health.
    PB w;
    w.boot();
    w.connect();
    Session g = w.s;
    g.grant.ordinal = w.rec()->assoc_ordinal - 1;  // o < oa: regression fence, written once
    w.core->onGrant(g, w.ev.running, g_pbClock);
    check((w.rec()->life_flags & kLifeFenceRegression) != 0, "H-fence-0", "T16 wrote the regression fence");
    w.s = g;
    for (int i = 0; i < 5; ++i) w.validate();
    check(IdfShim::dev().mark_valids == 0, "H-fence-1", "a fenced association never confirms the trial");
  }
  {
    // Readiness arrives later in the trial: confirmation then, not before.
    PB w;
    w.boot();
    w.connect();
    g_pbReady = false;
    w.validate();
    check(IdfShim::dev().mark_valids == 0, "H-late-ready-1", "not ready: no mark");
    g_pbReady = true;
    g_pbClock += 1000;
    const Step t = w.validate();
    check(isRow(t, "T09") && t.effect == StepEffect::Written && IdfShim::dev().mark_valids == 1, "H-late-ready-2",
          "ready and GRANTED before the deadline: T09");
  }
  {
    // No readiness port bound: never ready (fail closed).
    PB w;
    w.boot();
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, nullptr);
    w.connect();
    w.validate();
    check(IdfShim::dev().mark_valids == 0, "H-unbound", "without a readiness port nothing confirms");
  }
  {
    // Reviewer: logs/wifi-during-observation.log. A loss counted while the
    // guards observe is seen at the decision boundary, right before the call.
    PB w;
    w.boot();
    Barrier b;
    w.core->bindAuthority(&b);
    w.connect();
    b.live = false;  // the event task counted a loss during the observation
    const Step t = w.validate();
    check(t.effect == StepEffect::None && IdfShim::dev().mark_valids == 0 && b.asked >= 1 &&
              w.phase() == OtaCodes::kPhaseTrial,
          "W-boundary-1", "a loss at the decision boundary: no mark-valid, TRIAL kept");
    b.live = true;
    g_pbClock += 1000;
    const Step u = w.validate();
    check(isRow(u, "T09") && u.effect == StepEffect::Written && IdfShim::dev().mark_valids == 1, "W-boundary-2",
          "a later live, GRANTED connection confirms before the deadline");
  }
}

void testInconclusiveEvidence() {
  {
    // Reviewer case 1 (logs/boot-cases.log): the API read fails once at
    // boot, raw otadata shows the running entry pending. The supervision
    // stays open (Unknown is not "not pending") and the trial confirms.
    PB w;
    IdfShim::bootloaderBoot();
    g_pbClock = 500;
    w.observe();
    w.ev.running.img_state = OtaCodes::kImgNoEntry;  // IDF's NOT_FOUND for a failed read
    w.core.reset(new Core(w.st, w.rng));
    w.core->bindExecutor(&xfer(), coreClock);
    g_pbReady = true;
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, pbReady);
    Step b;
    w.core->begin(&b);
    w.early = w.core->recoverEarly(w.ev.running, w.ev.otadata);
    check(w.core->supervision() == OtaPostBoot::Supervision::Pending && w.core->validationPending(), "I1-1",
          "raw active entry pending for the running slot: supervised although the API read failed");
    w.connect();
    check(w.phase() == OtaCodes::kPhaseTrial, "I1-2", "T08 on fresh evidence at the first service");
    const Step t = w.validate();
    check(isRow(t, "T09") && t.effect == StepEffect::Written && IdfShim::dev().mark_valids == 1, "I1-3",
          "the trial is validated, not stranded");
  }
  {
    // Both the API and the raw read fail at boot: Unknown, observed again.
    PB w;
    w.boot();
    IdfShim::dev().state_read_fail = -1;
    IdfShim::dev().otadata_read_fail = true;
    // A fresh Core whose early evidence was unread.
    w.observe();
    w.ev.running.img_state = OtaCodes::kImgNoEntry;
    w.ev.otadata.read_ok = false;
    std::memset(w.ev.otadata.entry, 0, sizeof w.ev.otadata.entry);
    w.core.reset(new Core(w.st, w.rng));
    w.core->bindExecutor(&xfer(), coreClock);
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, pbReady);
    Step b;
    w.core->begin(&b);
    w.early = w.core->recoverEarly(w.ev.running, w.ev.otadata);
    check(w.core->supervision() == OtaPostBoot::Supervision::Unknown && w.core->validationPending(), "I2-1",
          "inconclusive at boot: Unknown, still supervised");
    const int writes = w.st.writes;
    for (int i = 0; i < 30; ++i) {
      g_pbClock += 100;
      w.validate();
    }
    check(IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 0 && w.st.writes == writes &&
              w.core->validationPending(),
          "I2-2", "unread evidence marks nothing and does not end the supervision (paced re-observation)");
    // Permanent: up to and beyond the deadline, never a mark; R-U writes nothing.
    w.connect();
    g_pbClock = Core::kTrialDeadlineMs + 60000;
    for (int i = 0; i < 20; ++i) {
      g_pbClock += 1000;
      w.validate();
    }
    check(IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 0 && w.st.writes == writes &&
              w.phase() == OtaCodes::kPhaseSelected && w.core->validationPending() && !w.core->halted(),
          "I2-3", "permanent read failure: fail closed (no mark, no write), no rollback invented");
    // The evidence becomes readable later in the boot: §9.4 decides on it.
    IdfShim::dev().state_read_fail = 0;
    IdfShim::dev().otadata_read_fail = false;
    g_pbClock += 1000;
    const Step t = w.validate();
    g_pbClock += 1000;
    const Step u = w.validate();
    check((t.effect == StepEffect::Restart || u.effect == StepEffect::Restart) && IdfShim::dev().mark_invalids == 1 &&
              IdfShim::dev().mark_valids == 0,
          "I2-4", "recovered evidence: local safety rolls back (R-U still wrote nothing this boot)");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "rollback_unspecified" &&
              field(w.event(2), "dest_img_state") == "invalid",
          "I2-5", "the next boot observes the invalidated destination (R-P5, no TRIAL was written)");
  }
  {
    // Reviewer case 2: one API read error exactly at the T10 decision.
    PB w;
    w.boot();
    w.connect();
    FaultFrom f(OtaBootEsp::control(w.ev.running), 1, 1, 1);
    w.core->bindBoot(&f, pbClock, kVer, kBuild, pbReady);
    g_pbClock = Core::kTrialDeadlineMs;
    w.s.grant.applied = false;  // no health: the deadline decides
    const Step t = w.validate();
    check(t.effect == StepEffect::None && w.core->validationPending() && w.core->counters().rollback_hold == 0 &&
              IdfShim::dev().mark_invalids == 0,
          "I3-1", "an inconclusive read at T10 neither clears the supervision nor holds it");
    g_pbClock += Core::kReobserveMs;
    const Step u = w.validate();
    check(isRow(u, "T10") && u.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1, "I3-2",
          "re-observed: T10 rolls back on positive evidence");
  }
  {
    // A guard whose evidence is unread at T09 neither marks nor rolls back.
    for (int fault : {1, 2, 4}) {
      PB w;
      w.boot();
      w.connect();
      FaultFrom f(OtaBootEsp::control(w.ev.running), fault, 1, 1);
      w.core->bindBoot(&f, pbClock, kVer, kBuild, pbReady);
      const Step t = w.validate();
      const std::string id = "I4-" + std::to_string(fault);
      check(isRow(t, "T09") && t.effect == StepEffect::None && IdfShim::dev().mark_valids == 0 &&
                IdfShim::dev().mark_invalids == 0 && !w.core->halted(),
            id + "-1", "an unread T09 guard: no mark either way");
      check(w.validate().effect == StepEffect::None && IdfShim::dev().mark_valids == 0, id + "-2",
            "re-observation is paced (kReobserveMs)");
      g_pbClock += Core::kReobserveMs;
      const Step u = w.validate();
      check(isRow(u, "T09") && u.effect == StepEffect::Written && IdfShim::dev().mark_valids == 1, id + "-3",
            "observed again: confirmed on positive evidence");
    }
  }
}

void testRollbackRetry() {
  {
    // Reviewer case (logs/boot-cases.log): a transient invalidation error.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::ErrorNoWrite;
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t = w.validate();
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::Normal;
    check(t.effect == StepEffect::None && t.why != nullptr && whyOf(t) == "rollback_failed_retry" &&
              IdfShim::dev().mark_invalids == 1 && w.core->validationPending() && !w.core->halted(),
          "R1-1", "a definite failure (otadata unchanged) is kept actionable, not held for the boot");
    g_pbClock += Core::kRetryFirstMs - 1;
    w.validate();
    check(IdfShim::dev().mark_invalids == 1, "R1-2", "the retry waits kRetryFirstMs");
    g_pbClock += 1;
    const Step u = w.validate();
    check(u.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 2 && IdfShim::dev().restart_requested,
          "R1-3", "retried with every precondition re-checked: the rollback lands");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "trial_rejected", "R1-4",
          "the next boot observes it (R-P5); never inferred from the call");
  }
  {
    // Persistent definite failure: bounded calls, then a restart that lets
    // the bootloader abort the pending entry.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::ErrorNoWrite;
    g_pbClock = Core::kTrialDeadlineMs;
    Step last = {StepEffect::None, nullptr, nullptr};
    for (int i = 0; i < 40 && last.effect != StepEffect::Restart; ++i) {
      last = w.validate();
      g_pbClock += 5000;
    }
    check(last.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == Core::kRollbackAttempts &&
              whyOf(last) == "rollback_failed_restart" && !IdfShim::dev().restart_requested,
          "R2-1", "persistent definite failure: kRollbackAttempts calls, then restart (no call loop)");
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::Normal;
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "trial_reset" &&
              field(w.event(2), "dest_img_state") == "aborted",
          "R2-2", "the bootloader aborted the pending entry: R-P4 trial_reset, observed");
  }
  {
    // The write landed, the call reported an error: uncertain, restart at once.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::ErrorAfterWrite;
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t = w.validate();
    check(t.effect == StepEffect::Restart && whyOf(t) == "rollback_uncertain_restart" &&
              IdfShim::dev().mark_invalids == 1 && w.entry(1).state == OtaCodes::kOtaInvalid,
          "R3-1", "INVALID landed behind an error: restart, never call again");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "trial_rejected", "R3-2",
          "R-P5 from the observed INVALID entry");
  }
  {
    // Erase-only cut: uncertain; restart once, the next boot observes it.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::EraseOnly;
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t = w.validate();
    for (int i = 0; i < 5; ++i) w.validate();
    check(t.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1, "R4-1",
          "erased active entry: restart at once; one call only");
    w.boot();
    w.connect();
    check(IdfShim::dev().running == 0 && field(w.event(2), "reason") == "rollback_unspecified" &&
              field(w.event(2), "dest_img_state") == "not_intact",
          "R4-2", "R-P7 from the observed non-intact entry");
  }
  {
    // Unsafe (no loadable source), later safe: hold, reassess, then roll back.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().unbootable[0] = true;
    g_pbClock = Core::kTrialDeadlineMs;
    w.validate();
    for (int i = 0; i < 10; ++i) w.validate();
    check(w.core->rollbackHeld() && w.core->counters().rollback_hold == 1 && IdfShim::dev().mark_invalids == 0 &&
              w.core->validationPending(),
          "R5-1", "no viable alternate: hold (reported once), no mark");
    IdfShim::dev().unbootable[0] = false;
    g_pbClock += Core::kRetryFirstMs;
    const Step t = w.validate();
    check(t.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1 && !w.core->rollbackHeld(), "R5-2",
          "fresh evidence establishes a safe rollback: the hold is left and the rollback lands");
  }
  {
    // A hold that stays unsafe is reassessed with a growing backoff, never a mark.
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().unbootable[0] = true;
    g_pbClock = Core::kTrialDeadlineMs;
    int calls = 0;
    for (int i = 0; i < 3600; ++i) {
      if (w.validate().why != nullptr) ++calls;
      g_pbClock += 1000;
    }
    check(IdfShim::dev().mark_invalids == 0 && w.core->counters().rollback_hold == 1 && calls <= 20 && calls >= 5,
          "R6-1", "an unsafe hold over an hour: bounded reassessments, no mark, one report");
  }
  {
    // PB-6 (reviewer: two selectable sectors name the candidate's slot).
    PB w;
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::setEntry(0, 4, 1);  // active: {4, PENDING_VERIFY} -> ota_1 (running)
    IdfShim::setEntry(1, 2, 2);  // alternate: {2, VALID} -> ota_1 as well
    const bool possible = esp_ota_check_rollback_is_possible();
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t = w.validate();
    check(possible && t.effect == StepEffect::None && IdfShim::dev().mark_invalids == 0 && w.core->rollbackHeld(),
          "R7-1", "IDF feasibility true, but the alternate maps to the running slot: no mark-invalid, hold");
  }
}

void testStartupBackstop() {
  {
    PB w;
    w.boot();  // the candidate, PENDING_VERIFY
    OtaBootEsp::disarmStartupBackstop();
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(OtaBootEsp::startupBackstopArmed(), "S-1", "a pending candidate arms the startup backstop");
    OtaBootEsp::disarmStartupBackstop();
    check(!OtaBootEsp::startupBackstopArmed(), "S-2", "disarmed once the Core supervises");
    // One inconclusive observation is retried.
    IdfShim::dev().state_read_fail = 1;
    IdfShim::dev().otadata_read_fail = false;
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(OtaBootEsp::startupBackstopArmed(), "S-3", "raw pending decides even when the API read failed");
    OtaBootEsp::disarmStartupBackstop();
  }
  {
    PB w;  // the source, VALID: a deliberate halt there is kept
    OtaBootEsp::disarmStartupBackstop();
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(!OtaBootEsp::startupBackstopArmed(), "S-4", "a valid source never arms it");
  }
}


// ---- C: crash / power cut before confirmation; N: never starts --------------------

void testCrashAndNeverStarts() {
  {  // C1: a reset during the trial (TRIAL durable): trial_reset
    PB w;
    w.boot();
    w.connect();
    check(w.phase() == OtaCodes::kPhaseTrial, "C1-1", "TRIAL");
    w.boot();  // watchdog / crash / power cut: the bootloader aborts
    check(IdfShim::dev().running == 0 && w.entry(1).state == OtaCodes::kOtaAborted, "C1-2",
          "PENDING_VERIFY -> ABORTED, the source runs");
    check(w.early.effect == StepEffect::None, "C1-3", "the rolled_back row names this boot: waits for its id");
    w.connect();
    check(isRow(w.first, "R-P4"), "C1-4", "R-P4");
    expectRolledBack(w, "C1-5", "trial_reset", "aborted");
  }
  {  // C2: a reset in the candidate's boot before T08: not_confirmed
    PB w;
    w.boot();
    w.boot();
    w.connect();
    expectRolledBack(w, "C2-1", "not_confirmed", "aborted");
  }
  {  // N1: the candidate never starts (the bootloader cannot load it): fallback_boot
    PB w;
    IdfShim::dev().unbootable[1] = true;
    w.boot();
    check(IdfShim::dev().running == 0 && w.entry(1).state == OtaCodes::kOtaPendingVerify, "N1-1",
          "the bootloader selected the candidate (PENDING_VERIFY) and loaded the source");
    check(!w.core->validationPending(), "N1-2", "the source is not pending: no local safety, no mark");
    w.connect();
    expectRolledBack(w, "N1-3", "fallback_boot", "pending_verify");
    w.receipts();
    w.boot();
    w.connect();
    check(w.phase() == 0 && w.entry(1).state == OtaCodes::kOtaAborted && IdfShim::dev().mark_invalids == 0,
          "N1-4", "retired; the next boot aborts the entry; nothing marked");
  }
  {  // N2: never starts, and the boot that saw it is cut before its row: not_confirmed
    PB w;
    IdfShim::dev().unbootable[1] = true;
    w.boot();
    w.boot();
    w.connect();
    expectRolledBack(w, "N2-1", "not_confirmed", "aborted");
  }
  {  // N vs B: a candidate that starts but fails health is trial_rejected (B1), never fallback_boot
    check(true, "N3", "covered by B1 (starts, fails health) versus N1 (never starts)");
  }
}

// ---- D: a fault / power cut at each boundary, then recovery to quiescence -----------

// The invariants of §9.1 / §4.5.7 over a whole multi-boot run.
struct Audit {
  std::map<int, std::string> seen;  // slot -> the published bytes, once seen
  bool changed = false;
  void note(PB& w) {
    const Record* r = w.rec();
    if (r == nullptr || r->phase == OtaCodes::kPhaseNone) return;
    for (int i = 0; i < 3; ++i) {
      if (r->slots[i].kind == OtaCodes::kKindEmpty) continue;
      const std::string e = w.event(i);
      if (e.empty()) continue;
      auto it = seen.find(i);
      if (it == seen.end()) seen[i] = e;
      else if (it->second != e) changed = true;
    }
  }
};

// Boots until quiescent (no restart pending, not validating, receipts done).
void settle(PB& w, Audit& a, int maxBoots = 6) {
  for (int b = 0; b < maxBoots; ++b) {
    if (!w.connected) w.connect();
    a.note(w);
    for (int k = 0; k < 4 && !w.core->halted(); ++k) {
      w.validate();
      a.note(w);
      w.receipts();
      g_pbClock += 20000;
    }
    if (!w.core->halted() && !w.core->validationPending()) return;
    w.boot();
  }
}

// What the run ended in, checked against the physical evidence.
void expectTruthful(PB& w, Audit& a, const std::string& id) {
  {
    const Record* r = selectedRecord(w.core->journal());
    std::printf("SWEEP %-8s phase=%u outcome=%u unres=%u running=ota_%d entry1=%u/%u boots=%d hold=%u\n", id.c_str(),
                r ? r->phase : 255u, r ? r->last_outcome : 255u, r ? r->unres_reason : 255u, IdfShim::dev().running,
                w.entry(1).seq, w.entry(1).state, w.bootIndex, w.core->counters().rollback_hold);
  }
  check(!a.changed, id + "-imm", "no published event ever changed its payload");
  check(IdfShim::dev().set_boots == 1, id + "-sel", "never a second selection");
  const Record* r = selectedRecord(w.core->journal());
  const bool valid = w.entry(1).intact && w.entry(1).seq == 2 && w.entry(1).state == OtaCodes::kOtaValid;
  const bool claimConfirmed = (r != nullptr && r->phase == OtaCodes::kPhaseConfirmed) ||
                              (r != nullptr && r->phase == OtaCodes::kPhaseNone && r->last_outcome == OtaCodes::kOutcomeConfirmed) ||
                              (a.seen.count(2) != 0 && parsesAs(a.seen[2], OtaProtocol::Kind::Confirmed));
  const bool claimRolled = (r != nullptr && r->phase == OtaCodes::kPhaseDoneRolledBack) ||
                           (r != nullptr && r->phase == OtaCodes::kPhaseNone && r->last_outcome == OtaCodes::kOutcomeRolledBack) ||
                           (a.seen.count(2) != 0 && parsesAs(a.seen[2], OtaProtocol::Kind::RolledBack));
  check(!claimConfirmed || (valid && IdfShim::dev().running == 1), id + "-conf",
        "confirmed only with otadata {2, VALID} and the candidate running");
  check(!claimRolled || (!valid && IdfShim::dev().running == 0), id + "-rb",
        "rolled_back only with the source running and the candidate entry not valid");
  check(!(claimConfirmed && claimRolled), id + "-one", "never both outcomes");
  check(r == nullptr || r->phase == OtaCodes::kPhaseNone || r->phase == OtaCodes::kPhaseUnresolved ||
            r->phase == OtaCodes::kPhaseConfirmed || r->phase == OtaCodes::kPhaseDoneRolledBack ||
            r->phase == OtaCodes::kPhaseDoneFailed,
        id + "-quiet", "quiescent: terminal, UNRESOLVED or retired (never a live trial left behind)");
  check(!w.core->validationPending() || w.core->counters().rollback_hold > 0, id + "-pend",
        "no image left pending without a decision");
}

void testFaultSweep() {
  // Journal faults at the n-th post-boot write (R-P2, T09, R-P*, T11 ...),
  // each kind, with and without a power cut right after it.
  const Fault kinds[] = {Fault::FailNoEffect, Fault::TornFail};
  int cases = 0;
  for (int at = 0; at < 4; ++at)
    for (const Fault f : kinds)
      for (int cut = 0; cut < 2; ++cut) {
        PB w;
        Audit a;
        const std::string id = "D-j" + std::to_string(at) + (f == Fault::TornFail ? "t" : "f") + (cut ? "c" : "");
        w.st.plan.assign(static_cast<size_t>(at), Fault::None);
        w.st.plan.push_back(f);
        w.boot();
        w.connect();
        a.note(w);
        w.validate();
        a.note(w);
        if (cut) w.boot();
        settle(w, a);
        expectTruthful(w, a, id);
        ++cases;
      }
  // otadata faults in the mark-valid call (T09), with the observation.
  const IdfShim::Rewrite marks[] = {IdfShim::Rewrite::ErrorNoWrite, IdfShim::Rewrite::OkNoWrite,
                                    IdfShim::Rewrite::EraseOnly, IdfShim::Rewrite::ErrorAfterWrite};
  const char* expect[] = {"trial_reset", "trial_reset", "rollback_unspecified", "confirmed"};
  for (int i = 0; i < 4; ++i) {
    PB w;
    Audit a;
    const std::string id = "D-mv" + std::to_string(i);
    w.boot();
    w.connect();
    IdfShim::dev().mark_valid = marks[i];
    const Step t = w.validate();
    check(t.effect == StepEffect::Restart && w.phase() == OtaCodes::kPhaseTrial, id + "-1",
          "no positive post-call observation: no write, restart");
    IdfShim::dev().mark_valid = IdfShim::Rewrite::Normal;
    w.boot();
    w.connect();
    a.note(w);
    if (std::string(expect[i]) == "confirmed") {
      check(isRow(w.first, "R-P3") && w.phase() == OtaCodes::kPhaseConfirmed &&
                field(w.event(2), "boot_id") == hexOf(w.s.conn.boot_id, 16),
            id + "-2", "R-P3: CONFIRMED by the boot that observes valid");
    } else {
      expectRolledBack(w, id + "-2", expect[i], i == 2 ? "not_intact" : "aborted");
    }
    settle(w, a);
    expectTruthful(w, a, id);
    ++cases;
  }
  // otadata faults in the rollback call (T10 / §9.4): never a loop.
  const IdfShim::Rewrite inv[] = {IdfShim::Rewrite::ErrorNoWrite, IdfShim::Rewrite::EraseOnly};
  for (int i = 0; i < 2; ++i) {
    PB w;
    const std::string id = "D-mi" + std::to_string(i);
    w.boot();
    w.connect();
    w.s.grant.applied = false;
    IdfShim::dev().mark_invalid = inv[i];
    g_pbClock = OtaCore::Core::kTrialDeadlineMs;
    const Step t = w.validate();
    // PB-5: a definite failure (otadata unchanged) is retried, bounded; an
    // uncertain one (the entry erased) restarts at once and is never retried.
    if (i == 0)
      check(t.effect == StepEffect::None && whyOf(t) == "rollback_failed_retry" &&
                w.core->validationPending() && !w.core->halted() && w.core->counters().rollback_hold == 0,
            id + "-1", "definite failure: kept actionable, retried after the wait, no confirmation");
    else
      check(t.effect == StepEffect::Restart && whyOf(t) == "rollback_uncertain_restart" &&
                w.core->halted(),
            id + "-1", "uncertain failure: restart at once (the bootloader decides), no confirmation");
    for (int k = 0; k < 10; ++k) {
      g_pbClock += 60000;
      w.validate();
    }
    check(IdfShim::dev().mark_invalids == (i == 0 ? OtaCore::Core::kRollbackAttempts : 1) &&
              IdfShim::dev().mark_valids == 0 && w.core->halted(),
          id + "-2", "a bounded number of rollback calls, then a restart; never marked valid");
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::Normal;
    w.boot();  // a later reset rolls back
    w.connect();
    check(w.phase() == OtaCodes::kPhaseDoneRolledBack && IdfShim::dev().running == 0, id + "-3",
          "the next reset rolls back; recovery records it");
    ++cases;
  }
  check(cases == 22, "D-n", "22 fault cases");
}

// ---- E: lost / duplicated events and receipts ---------------------------------------

void testReceipts() {
  PB w;
  w.boot();
  w.connect();
  w.validate();
  const std::string c = w.event(2);
  // A lost receipt: the node republishes; after a reboot every slot is replayed from the record.
  w.boot();
  w.connect();
  check(w.phase() == OtaCodes::kPhaseConfirmed && w.event(2) == c && w.first.effect == StepEffect::None, "E-1",
        "after a reboot CONFIRMED stays (R-Q), the same bytes are replayed");
  check(w.core->eventDue(w.s, g_pbClock) == 0, "E-2", "stop-and-wait from slot 1 again");
  // A staged receipt never retires.
  Record r = *w.rec();
  OtaProtocol::MessageBuilder b;
  const std::string d = hexOf(r.slots[2].payload_sha256, 32), cmdId = "cmd_" + hexOf(r.command_id, 8),
                    gen = "gen_" + hexOf(r.txn_generation, 16);
  b.addString("cmd", "ota_receipt");
  b.addUint("ota_v", 1);
  b.addString("command_id", cmdId.c_str());
  b.addString("node_generation", gen.c_str());
  b.addUint("event_seq", 3);
  b.addString("payload_sha256", d.c_str());
  b.addString("disposition", "awaiting_predecessor");
  b.addBool("final", false);
  const uint32_t need[] = {1};
  b.addUintArray("need", need, 1);
  const OtaCore::Receipt st = w.core->onReceipt(cmd(build(b)), w.s);
  check(st.kind == OtaCore::Receipt::Staged && st.need_mask == 1, "E-3", "staged, need [1]");
  check(w.core->service(w.s, g_pbClock).effect == StepEffect::None && w.phase() == OtaCodes::kPhaseConfirmed, "E-4",
        "never retired on a staged receipt");
  // A receipt for another digest is ignored.
  Record other = r;
  other.slots[2].payload_sha256[0] ^= 1;
  const OtaCore::Receipt bad = w.core->onReceipt(cmd(receiptMsg(other, 2)), w.s);
  check(bad.kind == OtaCore::Receipt::Ignored, "E-5", "a receipt naming another digest is ignored");
  std::memcpy(w.s.receipts.command_id, r.command_id, 8);
  w.s.receipts.final_mask = 1;
  check(w.core->service(w.s, g_pbClock).effect == StepEffect::None && w.phase() == OtaCodes::kPhaseConfirmed,
        "E-partial", "one final receipt cannot retire the remaining slots");
  // Duplicates of every final receipt: one retirement write.
  const int writes = w.st.writes;
  w.receipts();
  w.receipts();
  check(w.phase() == 0 && w.st.writes == writes + 1, "E-6", "duplicated final receipts: exactly one T11");
  check(!w.core->healthObservationDue(g_pbClock + 65000), "E-old-boot-health",
        "a replayed confirmation from an earlier boot cannot arm health observations");
  {
    PB torn;
    torn.boot();
    torn.connect();
    torn.validate();
    const std::string confirmed = torn.event(2);
    torn.st.plan.push_back(Fault::TornFail);
    const Step retire = torn.receipts();
    check(retire.effect == StepEffect::Restart && torn.core->halted(), "E-t11-uncertain",
          "uncertain retirement stops immediately, even though confirmation already exists");
    const int writes = torn.st.writes;
    torn.core->service(torn.s, g_pbClock + 60000);
    check(torn.st.writes == writes, "E-t11-no-retry", "no write after uncertainty in this boot");
    torn.boot();
    torn.connect();
    check(torn.phase() == OtaCodes::kPhaseUnresolved && torn.rec()->entry_phase == OtaCodes::kPhaseConfirmed &&
              torn.event(2) == confirmed, "E-t11-preserved",
          "R-D1 preserves the confirmed slot byte for byte; it does not invent a new outcome");
  }
}

// ---- F: a newer generation / revoked authority during the trial ---------------------

void testTrialGeneration() {
  PB w;
  const Record r0 = *w.rec();
  w.boot();
  w.connect();
  Session g = session(kOrd + 1, kGen2Seed);
  std::memcpy(g.conn.boot_id, w.s.conn.boot_id, 16);
  std::memcpy(g.grant.boot_id, w.s.conn.boot_id, 16);
  const Step t = w.core->onGrant(g, w.ev.running, g_pbClock);
  check(t.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseTrial && w.rec()->assoc_ordinal == kOrd + 1,
        "F-1", "TRIAL: T16 association only (§5.4)");
  w.s = g;
  const Step c = w.validate();
  check(c.effect == StepEffect::Written && w.phase() == OtaCodes::kPhaseConfirmed, "F-2",
        "the trial continues under txn_generation and confirms");
  check(field(w.event(2), "node_generation") == "gen_" + hexOf(r0.txn_generation, 16), "F-3",
        "events keep the transaction's generation (never relabelled)");
  // Fenced authority: evidence still flows, so health holds; nothing new is admitted.
  PB f;
  f.boot();
  f.connect();
  f.s.grant.authority = Authority::FencedRegressed;
  // Evidence still flows under a fenced grant (§5.3), but the Hub's answer
  // is contradictory: it is not trial health (PB-2), so no confirmation.
  check(f.validate().effect == StepEffect::None && f.phase() == OtaCodes::kPhaseTrial &&
            IdfShim::dev().mark_valids == 0,
        "F-4", "a fenced grant is not trial health: no confirmation (T10 at the deadline)");
  // C-6: no applied grant in this connection: no health; a new connection may bring it.
  PB z;
  z.boot();
  z.connect();
  z.s.grant.applied = false;
  check(z.validate().effect == StepEffect::None && z.phase() == OtaCodes::kPhaseTrial, "F-5",
        "C-6 / no grant: no confirmation in that connection");
}

// ---- G / H: wrong slot, wrong hash, contradictory or unreadable otadata ------------

void testContradictions() {
  {  // G1: the destination runs other bytes (wrong hash): R-P1, local safety rolls back
    PB w;
    w.img[200] ^= 1;  // observe() no longer recognises the artifact in ota_1
    w.boot();
    check(isRow(w.early, "R-P1") && w.early.effect == StepEffect::Written, "G1-1",
          "R-P1 identity_mismatch written before MQTT (no boot id needed)");
    expectUnresolved(w, "G1-2", OtaCodes::kUnresIdentityMismatch, "UNRESOLVED, no outcome event");
    const Step t = w.validate();
    check(isRow(t, "local_safety") && t.effect == StepEffect::Restart && IdfShim::dev().mark_valids == 0, "G1-3",
          "never confirmed; rolled back (local safety)");
    w.boot();
    w.connect();
    check(w.phase() == OtaCodes::kPhaseUnresolved && w.first.effect == StepEffect::None, "G1-4",
          "UNRESOLVED is quiescent (only a baseline leaves it)");
  }
  {  // G2: another writer changed the other sector: R-F (FOREIGN)
    PB w;
    IdfShim::setEntry(0, 5, 2);
    w.boot();
    expectUnresolved(w, "G2-1", OtaCodes::kUnresForeignOtadata, "R-F UNRESOLVED foreign_otadata, before MQTT");
  }
  {  // G3: the predicted sector erased after SELECTED (an erase cut): SELECTED + AMBIG, the source runs: R-P7
    PB w;
    IdfShim::blankEntry(1);
    w.boot();
    w.connect();
    expectRolledBack(w, "G3-1", "rollback_unspecified", "not_intact");
  }
  {  // H1: otadata unreadable: R-U, no journal write; the pending image is held (no blind mark)
    PB w;
    IdfShim::dev().otadata_read_fail = true;
    const int writes = w.st.writes;
    w.boot();
    w.connect();
    check(isRow(w.early, "R-U") && isRow(w.first, "R-U") && w.st.writes == writes, "H1-1",
          "R-U: nothing written this boot");
    const Step t = w.validate();
    check(t.effect == StepEffect::None && w.core->counters().rollback_hold == 1 && IdfShim::dev().mark_invalids == 0 &&
              IdfShim::dev().mark_valids == 0,
          "H1-2", "without a raw otadata read neither mark call is made: held pending");
    IdfShim::dev().otadata_read_fail = false;
    w.boot();  // the next reset aborts the trial
    w.connect();
    expectRolledBack(w, "H1-3", "not_confirmed", "aborted");
  }
}

// ---- J: repeated boots, no loops ---------------------------------------------------

void testRepeatedBoots() {
  PB w;
  w.boot();
  w.boot();
  w.connect();
  w.receipts();
  const int writes = w.st.writes, ow = IdfShim::dev().otadata_writes;
  for (int i = 0; i < 5; ++i) {
    w.boot();
    w.connect();
    w.validate();
    w.receipts();
  }
  check(w.st.writes == writes && IdfShim::dev().otadata_writes == ow && IdfShim::dev().running == 0, "J-1",
        "after a rollback, five more boots write nothing (journal or otadata)");
}

// ---- K / M: the source after rollback; an unknown journal schema --------------------

void testSchema() {
  PB w;
  // The candidate wrote a schema-2 record (unknown to this image) over both keys.
  for (int k = 0; k < 2; ++k) {
    Bytes b = w.st.val[k];
    b[4] = 2;  // schema
    uint32_t crc = OtaJournal::crc32(b.data(), kRecordSize - 4);
    for (int i = 0; i < 4; ++i) b[kRecordSize - 4 + i] = static_cast<uint8_t>(crc >> (8 * i));
    w.st.val[k] = b;
  }
  const Bytes a = w.st.val[0], b = w.st.val[1];
  w.boot();
  w.connect();
  check(w.core->journal().sel.state == State::Unreadable && w.st.val[0] == a && w.st.val[1] == b, "M-1",
        "FUTURE schema: unreadable, never rewritten");
  const Step t = w.validate();
  check(isRow(t, "local_safety") && t.effect == StepEffect::Restart && IdfShim::dev().mark_valids == 0, "M-2",
        "a trial image does not confirm over an unreadable journal (R-J3): it rolls back");
  w.boot();
  w.connect();
  check(w.st.val[0] == a && w.st.val[1] == b && IdfShim::dev().running == 0, "M-3",
        "the source keeps the unknown-schema evidence untouched");
}

void testLostSelectedAndUnavailableEvidence() {
  {  // selection completed, but T06 was lost: recover from VERIFIED + SEL.
    PB w(false);
    IdfShim::setEntry(1, 2, 0);
    w.boot();
    w.connect();
    check(w.phase() == OtaCodes::kPhaseTrial && parsesAs(w.event(1), OtaProtocol::Kind::Installed) &&
              field(w.event(1), "boot_id") == hexOf(w.rec()->admit_boot_id, 16),
          "LOST-T06-trial", "T08 recreates installed with the admitting boot, then confirms");
    w.validate();
    check(w.phase() == OtaCodes::kPhaseConfirmed, "LOST-T06-confirm", "positive T09 after recovered T08");
  }
  {  // Same missing T06, but candidate resets before T08.
    PB w(false);
    IdfShim::setEntry(1, 2, 0);
    w.boot();
    w.boot();
    w.connect();
    expectRolledBack(w, "LOST-T06-rollback", "not_confirmed", "aborted");
  }
  {  // R-U is sticky for this boot even if a later observation works.
    PB w;
    IdfShim::dev().otadata_read_fail = true;
    w.boot();
    const int writes = w.st.writes;
    IdfShim::dev().otadata_read_fail = false;
    w.connect();
    check(isRow(w.first, "R-U") && w.st.writes == writes, "RU-sticky", "no journal recovery later in R-U boot");
    w.validate();
    check(IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 1,
          "RU-safety", "fresh local safety evidence may roll back, never confirm");
  }
  {  // A rollback source with different bytes is not truthful rollback evidence.
    PB w;
    w.boot();
    w.connect();
    w.boot();
    RunningEvidence wrong = w.ev.running;
    wrong.sha256[0] ^= 1;
    w.core.reset(new Core(w.st, w.rng));
    Step step;
    w.core->begin(&step);
    step = w.core->recoverEarly(wrong, w.ev.otadata);
    check(isRow(step, "R-P1"), "RB-source-hash", "wrong source hash is identity_mismatch");
    expectUnresolved(w, "RB-no-claim", OtaCodes::kUnresIdentityMismatch, "no fabricated rollback event");
  }
}

// ---- R-V2 and the full §9.3 table on pure inputs ------------------------------------

Record pbRecord(uint8_t phase) {
  Record r = baseR(9);
  r.phase = phase;
  r.source_slot = {OtaCodes::kSubtypeOta0, kOta0Offset};
  r.dest_slot = {OtaCodes::kSubtypeOta1, kOta1Offset};
  pat(r.source_sha256, kRunSeed);
  r.source_len = kRunLen;
  pat(r.artifact_sha256, 9);
  r.artifact_size = 4096;
  // snapshot {1 VALID} / blank, pred sector 1 seq 2
  r.snap_seq0 = 1;
  r.snap_state0 = OtaCodes::kOtaValid;
  r.snap_flags = static_cast<uint8_t>(kSnapIntact0 | kSnapBlank1 | kSnapPredSector);
  r.pred_seq = 2;
  return r;
}

RunningEvidence runIn(int slot, bool artifact, uint8_t img) {
  RunningEvidence e;
  std::memset(&e, 0, sizeof e);
  e.slot = static_cast<uint8_t>(slot);
  e.img_state = img;
  e.identity_known = true;
  if (artifact) {
    pat(e.sha256, 9);
    e.len = 4096;
  } else {
    pat(e.sha256, kRunSeed);
    e.len = kRunLen;
  }
  return e;
}

OtadataEvidence od(uint32_t s1, uint32_t st1, bool blank1 = false) {
  OtadataEvidence o;
  std::memset(&o, 0, sizeof o);
  o.read_ok = true;
  putEntry(o.entry[0], 1, 2);
  if (blank1) std::memset(o.entry[1], 0xFF, 32);
  else putEntry(o.entry[1], s1, st1);
  return o;
}

void testRowTable() {
  using OtaPostBoot::decide;
  const uint8_t V = OtaCodes::kPhaseVerified, S = OtaCodes::kPhaseSelected, T = OtaCodes::kPhaseTrial;
  const uint8_t pend = OtaCodes::kOtaPendingVerify, valid = OtaCodes::kOtaValid;
  struct Case {
    const char* id;
    uint8_t phase;
    int slot;
    bool art;
    uint8_t api;
    uint32_t s1, st1;  // raw IDF state of sector 1 (0 NEW .. 4 ABORTED)
    bool blank1;
    Row row;
  } cases[] = {
      {"RT-V1", V, 0, false, valid, 0, 0, true, Row::RV1},          // VERIFIED, blank predicted sector: AMBIG
      {"RT-P2v", V, 1, true, pend, 2, 1, false, Row::RP2},          // VERIFIED + SEL(pending), D-ok
      {"RT-P2s", S, 1, true, pend, 2, 1, false, Row::RP2},
      {"RT-P8t", T, 1, true, pend, 2, 1, false, Row::RP8},          // D-ok pending in TRIAL of an earlier boot
      {"RT-P3", T, 1, true, valid, 2, 2, false, Row::RP3},
      {"RT-P8s", S, 1, true, valid, 2, 2, false, Row::RP8},         // valid without TRIAL (a dv=0 target)
      {"RT-P3api", T, 1, true, pend, 2, 2, false, Row::RP8},        // raw valid, API not: contradiction
      {"RT-P4t", T, 0, false, valid, 2, 4, false, Row::RP4},
      {"RT-P4s", S, 0, false, valid, 2, 4, false, Row::RP4},
      {"RT-P5t", T, 0, false, valid, 2, 3, false, Row::RP5},
      {"RT-P5v", V, 0, false, valid, 2, 3, false, Row::RP5},
      {"RT-P6", S, 0, false, valid, 2, 1, false, Row::RP6},
      {"RT-P6t", T, 0, false, valid, 2, 1, false, Row::RP8},       // S-ok pending in TRIAL
      {"RT-P7", S, 0, false, valid, 0, 0, true, Row::RP7},
      {"RT-P1", S, 1, false, pend, 2, 1, false, Row::RP1},          // destination runs other bytes
      {"RT-P1b", S, 0, true, valid, 2, 1, false, Row::RP1},         // source slot, artifact bytes
      {"RT-P8n", S, 0, false, valid, 2, 0, false, Row::RP8},        // S-ok with NEW
      {"RT-F", S, 0, false, valid, 9, 2, false, Row::RF},           // a seq neither pred nor p
  };
  for (const Case& c : cases) {
    const Record r = pbRecord(c.phase);
    const OtaPostBoot::Decision d = decide(r, runIn(c.slot, c.art, c.api), od(c.s1, c.st1, c.blank1));
    check(d.row == c.row, c.id, std::string("row ") + OtaPostBoot::rowName(c.row) + " (got " +
                                    OtaPostBoot::rowName(d.row) + ")");
  }
  // R-V2: after an earlier success the predicted sector holds an older entry (NOSEL witness).
  {
    Record r = pbRecord(V);
    r.source_slot = {OtaCodes::kSubtypeOta1, kOta1Offset};
    r.dest_slot = {OtaCodes::kSubtypeOta0, kOta0Offset};
    r.snap_seq0 = 1;
    r.snap_state0 = OtaCodes::kOtaValid;
    r.snap_seq1 = 2;
    r.snap_state1 = OtaCodes::kOtaValid;
    r.snap_flags = static_cast<uint8_t>(kSnapIntact0 | kSnapIntact1);  // pred sector 0
    r.pred_seq = 3;
    OtadataEvidence o;
    std::memset(&o, 0, sizeof o);
    o.read_ok = true;
    putEntry(o.entry[0], 1, 2);
    putEntry(o.entry[1], 2, 2);
    const OtaPostBoot::Decision d = decide(r, runIn(1, false, valid), o);
    check(d.row == Row::RV2 && d.write == OtaPostBoot::Write::Failed && d.needs_boot, "RT-V2",
          "VERIFIED + NOSEL: R-V2 failed / switch, after the boot_id");
    for (uint8_t phase : {S, T}) {
      r.phase = phase;
      const OtaPostBoot::Decision contradiction = decide(r, runIn(1, false, valid), o);
      check(contradiction.row == Row::RS1 && contradiction.write == OtaPostBoot::Write::Unresolved &&
                contradiction.unres_reason == OtaCodes::kUnresSelectionContradiction,
            "RT-S1", "durable selection with positive non-selection is unresolved");
    }
  }
  {  // R-U
    const Record r = pbRecord(S);
    OtadataEvidence o = od(2, 1);
    o.read_ok = false;
    check(decide(r, runIn(1, true, pend), o).row == Row::RU, "RT-U1", "otadata unread: R-U");
    RunningEvidence e = runIn(1, true, pend);
    e.identity_known = false;
    check(decide(r, e, od(2, 1)).row == Row::RU, "RT-U2", "H(R) unknown: R-U");
  }
  {  // not a post-boot phase
    check(decide(pbRecord(OtaCodes::kPhaseAuthorized), runIn(0, false, valid), od(2, 1)).row == Row::None, "RT-N",
          "AUTHORIZED is R-A2's, not a post-boot row");
  }
  {  // needs_boot exactly for the rows that name this boot
    const Record r = pbRecord(S);
    check(!decide(r, runIn(1, false, pend), od(2, 1)).needs_boot && decide(r, runIn(1, true, pend), od(2, 1)).needs_boot,
          "RT-B", "UNRESOLVED rows run before MQTT; TRIAL waits for the boot_id");
  }
  {  // rollbackTargetsRunning: only the running pending entry
    check(OtaPostBoot::rollbackTargetsRunning(runIn(1, true, pend), od(2, 1)), "RT-R1", "candidate pending, active");
    check(!OtaPostBoot::rollbackTargetsRunning(runIn(0, false, pend), od(2, 1)), "RT-R2",
          "the active pending entry is not the running slot: no mark_invalid");
  }
}

}  // namespace

void testRestartBudget() {
  OtaRestartBudget::Cell c;
  std::memset(&c, 0x5A, sizeof c);  // power-on garbage
  check(OtaRestartBudget::used(c) == 0, "B-0", "a garbled cell counts nothing");
  OtaRestartBudget::boot(&c, true, runIn(0, false, OtaCodes::kOtaValid));
  bool ok = true;
  for (uint32_t i = 0; i < OtaRestartBudget::kMax; ++i) ok = ok && OtaRestartBudget::take(&c);
  check(ok && OtaRestartBudget::used(c) == OtaRestartBudget::kMax, "B-1", "kMax restarts are allowed and counted");
  check(!OtaRestartBudget::take(&c) && OtaRestartBudget::used(c) == OtaRestartBudget::kMax, "B-2",
        "the next one is refused; the cell is unchanged");
  c.check ^= 1;
  check(OtaRestartBudget::used(c) == 0, "B-3", "a corrupted cell is never trusted as a count");
  OtaRestartBudget::clear(&c);
  check(OtaRestartBudget::take(&c) && OtaRestartBudget::used(c) == 0, "B-3a", "clear cannot bind a corrupt cell");
  OtaRestartBudget::boot(&c, false, runIn(0, false, OtaCodes::kOtaValid));
  OtaRestartBudget::take(&c);
  OtaRestartBudget::clear(&c);
  check(OtaRestartBudget::used(c) == 0 && OtaRestartBudget::take(&c) && OtaRestartBudget::used(c) == 1, "B-4",
        "cleared: a fresh budget");
  check(OtaRestartBudget::take(nullptr), "B-5", "no cell bound: §7.3 as written (always restart)");
}

void testSupervisionTable() {
  using OtaPostBoot::Supervision;
  using OtaPostBoot::supervision;
  const uint8_t pend = OtaCodes::kOtaPendingVerify, valid = OtaCodes::kOtaValid;
  // Running ota_1 with {2, x} active in sector 1, {1, VALID} in sector 0.
  check(supervision(runIn(1, true, pend), od(2, 1)) == Supervision::Pending, "SV-1", "API and raw pending");
  check(supervision(runIn(1, true, OtaCodes::kImgNoEntry), od(2, 1)) == Supervision::Pending, "SV-2",
        "NOT_FOUND but raw active entry pending for the running slot: pending");
  check(supervision(runIn(1, true, OtaCodes::kImgError), od(2, 1)) == Supervision::Pending, "SV-3",
        "API error, raw pending: pending");
  check(supervision(runIn(1, true, valid), od(2, 2)) == Supervision::NotPending, "SV-4", "both valid");
  OtadataEvidence unread = od(2, 1);
  unread.read_ok = false;
  check(supervision(runIn(1, true, OtaCodes::kImgNoEntry), unread) == Supervision::Unknown, "SV-5",
        "NOT_FOUND without a raw read: Unknown, never not-pending");
  check(supervision(runIn(1, true, OtaCodes::kImgError), od(2, 2)) == Supervision::Unknown, "SV-6",
        "an API error is never a positive not-pending");
  check(supervision(runIn(1, true, pend), unread) == Supervision::Pending, "SV-7", "API pending alone suffices");
  check(supervision(runIn(0, false, OtaCodes::kImgNoEntry), od(2, 2)) == Supervision::Unknown, "SV-8",
        "NOT_FOUND is no positive witness, whatever the raw entries say (re-acceptance finding 2)");
  RunningEvidence nos = runIn(1, true, valid);
  nos.slot = OtaJournal::kRunningSlotUnknown;
  check(supervision(nos, od(2, 2)) == Supervision::Unknown, "SV-9", "running slot unknown: Unknown");
  // PB-6 alternate.
  check(OtaPostBoot::alternateDistinct(runIn(1, true, pend), od(2, 1)), "SV-10", "alternate {1 VALID} -> ota_0");
  OtadataEvidence same = od(4, 1);
  putEntry(same.entry[0], 2, 2);  // {2, VALID} maps to ota_1 too
  check(!OtaPostBoot::alternateDistinct(runIn(1, true, pend), same), "SV-11", "alternate maps to the running slot");
  check(OtaPostBoot::rollbackCheck(runIn(1, true, pend), same) == OtaPostBoot::Rollback::Unsafe, "SV-12",
        "same-slot alternate: Unsafe");
  OtadataEvidence blankAlt = od(2, 1);
  std::memset(blankAlt.entry[0], 0xFF, 32);
  check(!OtaPostBoot::alternateDistinct(runIn(1, true, pend), blankAlt), "SV-13", "a blank alternate is none");
  check(OtaPostBoot::rollbackCheck(runIn(1, true, pend), od(2, 1)) == OtaPostBoot::Rollback::Safe, "SV-14",
        "distinct, pending, active = running: Safe");
}

// ---- Convergence: the independent re-acceptance findings -----------------------------
// (docs/OTA_POST_BOOT_RECOVERY.md §16; ~/nodegarden-ota-p4-reacceptance-20261123).

// Finding 2: "not pending" needs a positive witness from the API AND the raw
// sectors; erased or contradictory evidence keeps the supervision.
void testSupervisionWitness() {
  using OtaPostBoot::Supervision;
  using OtaPostBoot::supervision;
  const uint8_t valid = OtaCodes::kOtaValid;
  OtadataEvidence blank = od(2, 1);
  std::memset(blank.entry, 0xFF, sizeof blank.entry);
  check(supervision(runIn(1, true, OtaCodes::kImgNoEntry), blank) == Supervision::Unknown, "W-1",
        "erased otadata + NOT_FOUND: Unknown (the reviewer's blank+notfound)");
  check(supervision(runIn(0, false, valid), blank) == Supervision::Unknown, "W-2",
        "erased otadata + API VALID: no raw witness, Unknown");
  check(supervision(runIn(0, false, valid), od(2, 1)) == Supervision::NotPending, "W-3",
        "fallback boot: own {1 VALID} while the unloadable candidate is active: not pending");
  OtadataEvidence ownAborted = od(2, 1);
  putEntry(ownAborted.entry[0], 1, 4);  // raw IDF ABORTED
  check(supervision(runIn(0, false, valid), ownAborted) == Supervision::Unknown, "W-4",
        "no selectable entry of the running slot: Unknown");
  OtadataEvidence twoOwn = od(3, 2);  // {1 VALID} ota_0, {3 VALID} ota_0: newest own
  putEntry(twoOwn.entry[0], 1, 1);  // raw IDF PENDING_VERIFY
  check(supervision(runIn(0, false, valid), twoOwn) == Supervision::NotPending, "W-5",
        "the newest own entry decides (an older pending one is not selected)");
}

void testUnknownSupervision() {
  {  // U-1..3: the reviewer's probe: blank raw + NOT_FOUND at the early
     // observation; the fresh observation shows the pending candidate.
    PB w;
    w.boot();
    w.core.reset(new Core(w.st, w.rng));
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, pbReady);
    Step b;
    w.core->begin(&b);
    OtadataEvidence raw = w.ev.otadata;
    std::memset(raw.entry, 0xFF, sizeof raw.entry);
    RunningEvidence run = w.ev.running;
    run.img_state = OtaCodes::kImgNoEntry;
    w.core->recoverEarly(run, raw);
    check(w.core->supervision() == OtaPostBoot::Supervision::Unknown && w.core->validationPending(), "U-1",
          "blank + NOT_FOUND keeps the supervision (was NotPending: worker off)");
    w.connect();
    g_pbClock = Core::kTrialDeadlineMs + 1000;
    const Step st = w.validate();
    check(st.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1 && IdfShim::dev().mark_valids == 0,
          "U-2", "fresh pending evidence: rolled back by the still-running worker, never confirmed");
  }
  {  // U-4..8: evidence unavailable for the whole boot, past the deadline,
     // then available again.
    PB w;
    IdfShim::dev().state_read_fail = -1;
    IdfShim::dev().otadata_read_fail = true;
    w.boot();
    check(w.core->supervision() == OtaPostBoot::Supervision::Unknown && w.core->validationPending(), "U-4",
          "unread at boot: Unknown, supervised");
    w.connect();
    int unavailable = 0, steps = 0;
    for (g_pbClock = 1000; g_pbClock <= Core::kTrialDeadlineMs + 60000; g_pbClock += 500) {
      const Step st = w.validate();
      if (st.why != nullptr) ++steps;
      if (whyOf(st) == "evidence_unavailable") ++unavailable;
    }
    check(unavailable == steps && steps > 300 && IdfShim::dev().mark_valids == 0 &&
              IdfShim::dev().mark_invalids == 0 && !w.core->halted() && w.core->validationPending(),
          "U-5", "repeated rechecks paced at kReobserveMs; no mark, no restart, still supervised past the deadline");
    check(w.phase() == OtaCodes::kPhaseSelected, "U-6", "R-U: nothing written, no TRIAL, no outcome invented");
    IdfShim::dev().state_read_fail = 0;
    IdfShim::dev().otadata_read_fail = false;
    g_pbClock += 1000;
    const Step known = w.validate();
    check(known.effect == StepEffect::Restart && IdfShim::dev().mark_invalids == 1 &&
              IdfShim::dev().mark_valids == 0,
          "U-7", "evidence back: known pending, §9.4 local safety rolls back");
  }
  {  // U-8: a source read inconclusively at boot ends the supervision once
     // positively witnessed not pending.
    PB w;
    w.boot();
    w.connect();
    for (int i = 0; i < 3; ++i) {
      g_pbClock += 1000;
      w.validate();
    }
    check(w.phase() == OtaCodes::kPhaseConfirmed, "U-8a", "confirmed");
    IdfShim::dev().state_read_fail = -1;
    w.boot();  // the confirmed candidate, VALID; the API read fails
    check(w.core->validationPending(), "U-8b", "API NOT_FOUND on a confirmed image: Unknown, supervised");
    IdfShim::dev().state_read_fail = 0;
    g_pbClock += 1000;
    const Step st = w.validate();
    check(whyOf(st) == "not_pending" && !w.core->validationPending() && IdfShim::dev().mark_invalids == 0, "U-8",
          "readable again: positively not pending, supervision ends, no mark");
  }
}

// Finding 5: once T10 / §9.4 is selected, no later pass reaches T09.
void testRollbackLatch() {
  {  // L-1..3: the reviewer's sequence, then the call succeeds.
    PB w;
    w.boot();
    w.connect();
    BootProbe ctl(OtaBootEsp::control(w.ev.running), 2, 1);
    w.core->bindBoot(&ctl, pbClock, kVer, kBuild, pbReady);
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::ErrorNoWrite;
    const Step a = w.validate();
    g_pbClock += Core::kRetryFirstMs;
    const Step b = w.validate();
    check(isRow(a, "T10") && whyOf(a) == "rollback_failed_retry" && isRow(b, "T10") &&
              IdfShim::dev().mark_valids == 0 && IdfShim::dev().mark_invalids == 2,
          "L-1", "identity guard failed -> T10; failed unchanged call; the next pass is T10 again, never T09");
    w.connect();  // a later grant / health on a fresh connection
    g_pbClock += Core::kRetryFirstMs;
    IdfShim::dev().mark_invalid = IdfShim::Rewrite::Normal;
    const Step c = w.validate();
    check(isRow(c, "T10") && c.effect == StepEffect::Restart && IdfShim::dev().mark_valids == 0 &&
              IdfShim::dev().mark_invalids == 3,
          "L-2", "a later grant does not reopen T09; the retried call lands and restarts");
    w.boot();
    w.connect();
    expectRolledBack(w, "L-3", "trial_rejected", "invalid");
  }
  {  // L-4: a hold selected before the deadline (alternate not loadable)
     // stays a hold when the guards read clean again.
    PB w;
    w.boot();
    w.connect();
    IdfShim::dev().unbootable[0] = true;
    BootProbe ctl(OtaBootEsp::control(w.ev.running), 2, 1);
    w.core->bindBoot(&ctl, pbClock, kVer, kBuild, pbReady);
    const Step a = w.validate();
    for (int i = 0; i < 8; ++i) {
      g_pbClock += Core::kRetryMaxMs / 4;
      if (g_pbClock >= Core::kTrialDeadlineMs) break;
      w.validate();
    }
    check(whyOf(a) == "rollback_not_possible" && w.core->rollbackHeld() && IdfShim::dev().mark_valids == 0 &&
              w.phase() == OtaCodes::kPhaseTrial,
          "L-4", "held pending; clean guards and a live grant never confirm the rejected trial");
  }
}

// PB-1 (re-acceptance): no TRIAL written once the deadline passed or T10 /
// §9.4 was selected; the deadline is latched across a clock wrap.
void testLateConnack() {
  {
    PB w;
    w.boot();
    g_pbClock = Core::kTrialDeadlineMs - 1;
    w.connect();
    check(isRow(w.first, "R-P2") && w.phase() == OtaCodes::kPhaseTrial, "D-1", "CONNACK at 299,999 ms: TRIAL");
  }
  {
    PB w;
    w.boot();
    g_pbClock = Core::kTrialDeadlineMs;
    w.connect();
    check(isRow(w.first, "R-P2") && whyOf(w.first) == "trial_deadline" && w.first.effect == StepEffect::None &&
              w.phase() == OtaCodes::kPhaseSelected,
          "D-2", "CONNACK at exactly 300,000 ms: no TRIAL, record stays SELECTED");
    const Step st = w.validate();
    check(isRow(st, "local_safety") && st.effect == StepEffect::Restart && IdfShim::dev().mark_valids == 0, "D-2b",
          "§9.4 local safety rolls back");
    w.boot();
    w.connect();
    expectRolledBack(w, "D-2c", "rollback_unspecified", "invalid");
  }
  {  // The reviewer's case: offline hold at 300,001, then the first CONNACK.
    PB w;
    w.boot();
    IdfShim::dev().unbootable[0] = true;
    g_pbClock = Core::kTrialDeadlineMs + 1;
    const Step a = w.validate();
    w.connect();
    check(whyOf(a) == "rollback_not_possible" && whyOf(w.first) == "trial_deadline" &&
              w.phase() == OtaCodes::kPhaseSelected && IdfShim::dev().mark_valids == 0,
          "D-3", "offline hold, then CONNACK at 300,001: no late trial boot_id");
    g_pbClock += 20000;
    w.core->service(w.s, g_pbClock);  // a reconnect's service
    check(w.phase() == OtaCodes::kPhaseSelected, "D-4", "a later service / reconnect writes no TRIAL either");
  }
  {  // The 32-bit clock wraps before the first CONNACK.
    PB w;
    w.boot();
    IdfShim::dev().unbootable[0] = true;
    g_pbClock = Core::kTrialDeadlineMs + 1;
    w.validate();
    g_pbClock = 1000;  // millis() wrapped
    w.connect();
    const Step st = w.validate();
    check(w.phase() == OtaCodes::kPhaseSelected && !isRow(st, "T09") && IdfShim::dev().mark_valids == 0, "D-5",
          "a wrapped clock reopens neither the TRIAL nor T09");
  }
  {  // Deadline observed only through the T08 barrier (no validate before).
    PB w;
    w.boot();
    g_pbClock = Core::kTrialDeadlineMs + 5;
    w.connect();
    g_pbClock = 2000;  // wrapped after the barrier saw the deadline
    const Step st = w.validate();
    check(w.phase() == OtaCodes::kPhaseSelected && isRow(st, "local_safety"), "D-6",
          "the deadline seen at the barrier stays passed");
  }
  {  // Unavailable evidence at the CONNACK: R-U writes nothing (unchanged).
    PB w;
    w.boot();
    IdfShim::dev().otadata_read_fail = true;
    g_pbClock = 1000;
    w.connect();
    check(w.phase() == OtaCodes::kPhaseSelected && isRow(w.first, "R-U"), "D-7", "R-U: no TRIAL");
  }
}

// PB-7: the Core's restart cause; only storage alone with no boot-state call.
void testRestartCause() {
  {  // K-1: the rolled-back source's R-P4 write is torn: storage alone.
    PB w;
    w.boot();
    w.connect();
    w.boot();  // aborted: the source runs
    w.st.plan.push_back(Fault::TornFail);
    w.connect();
    check(w.first.effect == StepEffect::Restart && w.core->storageRestartOnly(), "K-1",
          "R-P4 UNCERTAIN on the valid source: a storage restart");
  }
  for (const Fault fault : {Fault::FailNoEffect, Fault::TornFail}) {  // K-2: T06 after set_boot
    PB w(false);
    w.st.plan.push_back(fault);
    const Step t = w.run();
    check(t.effect == StepEffect::Restart && w.core->halted() && !w.core->storageRestartOnly() &&
              IdfShim::dev().set_boots == 1,
          fault == Fault::FailNoEffect ? "K-2a" : "K-2b",
          "set_boot OK, T06 not durable: a boot-state restart, never budgeted");
  }
  {  // K-3: T08 not durable on the pending candidate.
    PB w;
    w.boot();
    w.st.plan.push_back(Fault::TornFail);
    w.connect();
    check(w.first.effect == StepEffect::Restart && !w.core->storageRestartOnly(), "K-3",
          "T08 of the pending candidate: never budgeted");
  }
  {  // K-4: T09 / T10 restarts.
    PB w;
    w.boot();
    w.connect();
    w.st.plan.push_back(Fault::FailNoEffect);
    const Step t9 = w.validate();
    check(t9.effect == StepEffect::Restart && !w.core->storageRestartOnly(), "K-4a", "T09 restart: boot-state");
    PB v;
    v.boot();
    v.connect();
    g_pbClock = Core::kTrialDeadlineMs;
    const Step t10 = v.validate();
    check(t10.effect == StepEffect::Restart && !v.core->storageRestartOnly(), "K-4b", "T10 restart: boot-state");
  }
}

// Finding 3: the startup backstop's device path over the shim's esp_timer.
void testStartupBackstopFaults() {
  using IdfShim::dev;
  {
    PB w;
    w.boot();
    OtaBootEsp::disarmStartupBackstop();
    dev().time_us = 500000;
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(OtaBootEsp::startupBackstopArmed() && dev().timer_due_us == 299500000ull, "S-5",
          "pending: one-shot due at the deadline less the time already run");
    check(IdfShim::fireTimer() && dev().restarts == 1, "S-6", "its callback restarts without a loop pass");
    OtaBootEsp::disarmStartupBackstop();
  }
  {
    PB w;
    w.boot();
    OtaBootEsp::disarmStartupBackstop();
    dev().state_read_fail = -1;
    dev().otadata_read_fail = true;
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(OtaBootEsp::startupBackstopArmed() && IdfShim::fireTimer() && dev().restarts == 1, "S-7",
          "three inconclusive observations: armed anyway, and it fires");
    OtaBootEsp::disarmStartupBackstop();
  }
  for (int fault = 1; fault <= 2; ++fault) {
    PB w;
    w.boot();
    OtaBootEsp::disarmStartupBackstop();
    dev().timer_fault = fault;
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(!OtaBootEsp::startupBackstopArmed() && dev().restarts == 1, fault == 1 ? "S-8" : "S-9",
          fault == 1 ? "timer create fails on a pending image: restart now (fail closed)"
                     : "timer start fails on a pending image: restart now (fail closed)");
  }
  {
    PB w;
    w.boot();
    OtaBootEsp::disarmStartupBackstop();
    dev().state_read_fail = -1;
    dev().otadata_read_fail = true;
    dev().timer_fault = 1;
    dev().time_us = 500000;
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    check(!OtaBootEsp::startupBackstopArmed() && dev().restarts == 0, "S-10",
          "inconclusive + no timer: no restart per boot (could be a valid source)");
    dev().time_us = 299999999;
    OtaBootEsp::startupHalted();
    check(dev().restarts == 0, "S-11", "the halt loop waits until the deadline");
    dev().time_us = 300000000;
    OtaBootEsp::startupHalted();
    check(dev().restarts == 1, "S-12", "the halt loop restarts at the deadline without a timer");
  }
  {
    PB w;  // the source, VALID
    OtaBootEsp::disarmStartupBackstop();
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    dev().time_us = 900000000;
    OtaBootEsp::startupHalted();
    check(!OtaBootEsp::startupBackstopArmed() && dev().restarts == 0, "S-13",
          "a witnessed valid source: its deliberate halt is kept");
  }
  {
    PB w;
    w.boot();
    OtaBootEsp::disarmStartupBackstop();
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    dev().wdt_enrolled = false;
    OtaBootEsp::loopHandoff(true, true);
    check(OtaBootEsp::startupBackstopArmed(), "S-14", "enableLoopWDT() did not enroll: the backstop stays armed");
    dev().wdt_enrolled = true;
    OtaBootEsp::loopHandoff(false, true);
    check(OtaBootEsp::startupBackstopArmed(), "S-15", "no started Core: stays armed");
    OtaBootEsp::loopHandoff(true, true);
    check(!OtaBootEsp::startupBackstopArmed() && !IdfShim::fireTimer() && dev().restarts == 0, "S-16",
          "Core started and loop task on the watchdog: disarmed, timer gone");
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    dev().wdt_enrolled = false;
    OtaBootEsp::loopHandoff(true, false);
    check(!OtaBootEsp::startupBackstopArmed(), "S-17", "nothing pending any more: disarmed");
  }
  // With no loop watchdog, a rejected trial can enter HOLD before or at
  // the deadline. At expiry the timer callback may already be dispatched.
  for (bool overlap : {false, true}) {
    PB w;
    w.boot();
    OtaBootEsp::armStartupBackstop(Core::kTrialDeadlineMs);
    dev().wdt_enrolled = false;
    OtaBootEsp::loopHandoff(true, w.core->validationPending());
    check(OtaBootEsp::startupBackstopArmed() && dev().timer_running, "S-18", "startup still covered");
    w.connect();
    dev().unbootable[0] = true;
    dev().timer_fire_on_stop = overlap;
    BootProbe ctl(OtaBootEsp::control(w.ev.running), 2, 1);
    if (overlap) g_pbClock = Core::kTrialDeadlineMs;
    else w.core->bindBoot(&ctl, pbClock, kVer, kBuild, pbReady);  // early trial guard failure
    dev().time_us = static_cast<int64_t>(g_pbClock) * 1000;
    const Step held = w.validate();
    check(whyOf(held) == "rollback_not_possible" && w.core->rollbackHeld() && w.core->validationPending(),
          "S-19", "unloadable fallback: the Core holds and continues supervision");
    dev().time_us = 300000000;
    const bool fired = IdfShim::fireTimer();
    check(!fired && !OtaBootEsp::startupBackstopArmed() && dev().timer_stops == 1 && dev().restarts == 0 &&
              !dev().restart_requested && dev().mark_valids == 0 && dev().mark_invalids == 0,
          overlap ? "S-20-race" : "S-20", "the startup timer cannot restart a held candidate");
    dev().unbootable[0] = false;
    if (overlap) dev().mark_invalid = IdfShim::Rewrite::ErrorAfterWrite;
    g_pbClock = Core::kTrialDeadlineMs + Core::kRetryFirstMs;
    const Step retry = w.validate();
    check(retry.effect == StepEffect::Restart && !w.core->storageRestartOnly() && !w.core->rollbackHeld() &&
              dev().mark_invalids == 1 && (overlap ? whyOf(retry) == "rollback_uncertain_restart" : dev().restart_requested),
          "S-21", "a recovered fallback allows rollback and its mandatory restart");
    OtaBootEsp::disarmStartupBackstop();
  }
}

void testRestartBudgetBoot() {
  const RunningEvidence run = runIn(0, false, OtaCodes::kOtaValid);
  OtaRestartBudget::Cell c;
  std::memset(&c, 0x5A, sizeof c);
  OtaRestartBudget::boot(&c, true, run);
  check(OtaRestartBudget::used(c) == 0, "B-6", "garbage after a software reset: zero");
  OtaRestartBudget::take(&c);
  OtaRestartBudget::take(&c);
  OtaRestartBudget::take(&c);
  OtaRestartBudget::Cell keep = c;
  OtaRestartBudget::boot(&keep, true, run);
  check(OtaRestartBudget::used(keep) == 3, "B-7", "software reset, same image: the count is kept");
  OtaRestartBudget::Cell power = c;
  OtaRestartBudget::boot(&power, false, run);
  check(OtaRestartBudget::used(power) == 0, "B-8", "any other reset (power-on, watchdog, ...): zero");
  OtaRestartBudget::Cell other = c;
  RunningEvidence changed = run;
  changed.sha256[31] ^= 1;
  OtaRestartBudget::boot(&other, true, changed);
  check(OtaRestartBudget::used(other) == 0 && OtaRestartBudget::take(&other) && OtaRestartBudget::used(other) == 1,
        "B-9", "another image: a fresh budget of its own");
  OtaRestartBudget::Cell torn = c;
  torn.image[31] ^= 1;
  OtaRestartBudget::boot(&torn, true, run);
  check(OtaRestartBudget::used(torn) == 0, "B-10", "a cell whose check fails is never trusted");

  using OtaRestartBudget::eligible;
  const OtadataEvidence raw = od(2, 2);
  check(eligible(c, run, raw) && eligible(c, run, od(2, 4)) && eligible(c, run, od(0, 0, true)),
        "B-11", "a verified source can be a fallback, have an aborted alternate or stand alone");
  const uint8_t notValid[] = {OtaCodes::kOtaInvalid, OtaCodes::kOtaAborted, OtaCodes::kOtaNew,
                              OtaCodes::kOtaPendingVerify, OtaCodes::kOtaUndefined, OtaCodes::kOtaOther,
                              OtaCodes::kImgNoEntry, OtaCodes::kImgError};
  for (uint8_t state : notValid) {
    check(!eligible(c, runIn(0, false, state), raw), "B-12", "API must explicitly report VALID");
  }
  for (uint32_t state : {0u, 1u, 2u, 3u, 4u, 42u, 0xFFFFFFFFu}) {
    check(!eligible(c, run, od(3, state)), "B-13", "a second reference to the running slot is ambiguous");
    OtadataEvidence first = raw;
    putEntry(first.entry[0], 1, state);
    check(eligible(c, run, first) == (state == 2), "B-14", "running-slot entry must be VALID");
  }
  OtadataEvidence bad = raw;
  bad.entry[1][28] ^= 1;
  check(!eligible(c, run, bad) && !eligible(c, run, od(2, 1)), "B-15", "torn or pending alternate");
  bad = raw;
  bad.read_ok = false;
  check(!eligible(c, run, bad), "B-16", "unreadable sectors");
  bad = raw;
  std::memset(bad.entry[0], 0xFF, 32);
  check(!eligible(c, run, bad), "B-17", "only the other slot has an entry");
  check(!eligible(c, changed, raw), "B-18", "same prefix, different running image at decision");

  const auto checkBinding = [&](const RunningEvidence& next, bool canBind) {
    check(!eligible(c, next, raw), "B-19", "unknown or different identity at decision");
    other = c;
    OtaRestartBudget::boot(&other, true, next);
    check(OtaRestartBudget::used(other) == 0 && !eligible(other, run, raw) && eligible(other, next, raw) == canBind,
          "B-20", "only a known image may start a fresh budget");
  };
  changed = run;
  changed.identity_known = false;
  checkBinding(changed, false);
  changed = run;
  changed.len = 0;
  checkBinding(changed, false);
  checkBinding(runIn(kRunningSlotUnknown, false, OtaCodes::kOtaValid), false);
  checkBinding(runIn(1, false, OtaCodes::kOtaValid), true);
  changed = run;
  ++changed.len;
  checkBinding(changed, true);
  changed = run;
  std::memset(changed.sha256, 0, 4);
  OtaRestartBudget::boot(&other, true, changed);
  OtaRestartBudget::take(&other);
  OtaRestartBudget::boot(&other, true, changed);
  check(eligible(other, changed, raw) && OtaRestartBudget::used(other) == 1, "B-21", "zero prefix is not unknown");
}

int main() {
  testRowTable();
  testSuccess();
  testHealthFailure();
  testTrialWriteBoundary();
  testConfirmationEvidence();
  testCrashAndNeverStarts();
  testFaultSweep();
  testReceipts();
  testTrialGeneration();
  testContradictions();
  testRepeatedBoots();
  testSchema();
  testLostSelectedAndUnavailableEvidence();
  testHealthPacing();
  testTrialHealthPredicate();
  testInconclusiveEvidence();
  testRollbackRetry();
  testStartupBackstop();
  testSupervisionTable();
  testRestartBudget();
  testSupervisionWitness();
  testUnknownSupervision();
  testRollbackLatch();
  testLateConnack();
  testRestartCause();
  testStartupBackstopFaults();
  testRestartBudgetBoot();
  std::printf("ota post-boot: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
