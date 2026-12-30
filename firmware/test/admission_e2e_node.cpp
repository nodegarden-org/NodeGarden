// The node side of test/admission_e2e.py: the production session control
// plane AND the production OTA core wiring (test/session_harness.h: real
// mqtt_client.cpp - Tracker, Link, hello, sessionOwner -> OtaCore::Core -
// over the pinned espMqttClient with an offline transport), driven line by
// line from stdin. No network, no flash.
//
// What is fake: the NVS journal store (two keys in a file, so a "reboot" is a
// new process over the same file), the admission nonce source, the platform
// evidence (a fixed running image with its H(R), a valid otadata entry) and
// the executor: this file is built with NG_OTA_TEST_EXECUTOR, so the hello
// reports `test_fake` and the Core's evidence says TestFake (host-only; the
// header refuses the flag in a target build). Nothing downloads or flashes.
//
//   admission_e2e_node <store file> <boot seed>
//
// Commands (one per line; each ends with "END"): as session_e2e_node.cpp
// (establish, iter, advance, deliver, mqtt_drop, wifi_down, wifi_up, state,
// cfg, acks, ackall), plus
//   journal          print "JOURNAL <state> <phase> <hw_op_seq> <record_seq>"
//   fault <f> [n]    the next journal write (n writes for fail): fail | torn | none
//   loss_in_evidence the next admission evidence collection delivers a Wi-Fi
//                    STA_DISCONNECTED on the event "task" while it runs
//   evidence <e>     the evidence from now on: ok | unread (H(R) not
//                    computable and otadata unread: §9.3 R-U)
//   counters         print "COUNTERS <inconsistent> <receipt_ignored> <authorize_ignored>"
// Output: every PUBLISH since the last command as "PUB <topic> <payload>",
// then "CLOCK <ms>", then "END".
//
// Build: as session_e2e_node.cpp, with -DNG_OTA_TEST_EXECUTOR and this file.
//
// Firmware Execution (test/execution_e2e.py): built additionally with
// -DNG_OTA_EXECUTOR_ESP, -I test/idf_shim, test/idf_shim/idf_shim.cpp and the
// executor sources, and started as
//   admission_e2e_node <store file> <boot seed> <artifact file>
// the production owner binds the REAL ESP32 executor adapter
// (src/ota/ota_exec_esp.cpp) over the IDF host shim, whose HTTP server
// serves the artifact file (the bytes the Hub's FirmwareStore serves) and
// whose flash holds the partitions.csv layout; the admission evidence then
// reads the shim's raw otadata. Extra commands:
//   shim <knob> <v>  drop_at | eof_at | gap_ms | connect_ms | dns_ms | dns
//                    (now | never | fail) | write_fail_at | end_fail |
//                    set_boot (normal | error | lost | erase | foreign)
//   one              one pass of main.cpp's loop (loopBody), no second pass
//   exec             print "EXEC <begins> <set_boots> <otadata_writes>
//                    <running_programmed> <dest_matches_artifact>
//                    <restart_wanted> <restart_selected 0 none | 1 now |
//                    2 after_flush> <restart_passes> <blocking_calls>
//                    <core_halted> <wifi_connected>"
// Without the third argument nothing changes: no executor is bound.
//
// Post-Boot (test/post_boot_e2e.py; docs/OTA_POST_BOOT_RECOVERY.md): built
// additionally with -DNG_OTA_DEFERRED_VALIDATION and src/ota/ota_boot_esp.cpp,
// and started as
//   admission_e2e_node <store file> <boot seed> <artifact file> <device file>
// the shim's device (flash and running slot) persists in <device file>, so a
// new process is a reboot of the same device: at start the pinned
// bootloader model runs (IdfShim::bootloaderBoot), the running slot, its API
// state and its H(R) are observed from the shim (the artifact's identity and
// NGFWID2 labels when ota_1 holds it; the fixed source stand-in otherwise),
// and the REAL trial controls (OtaBootEsp) are bound. The device is saved
// after every command that changed it (a cut between commands loses
// nothing that the device kept). Extra commands:
//   shim mark_valid | mark_invalid  normal | error | lost | erase | after
//   shim unbootable_1 1             the bootloader cannot load ota_1
//   shim unbootable_0 0|1           the same for ota_0, kept across boots
//   fence            print "FENCE <ram verdict> <association record's durable
//                    fence flags | -1>" (R4c F2.1)
//   boot             print "BOOT <loaded slot> <seq0> <state0> <seq1> <state1>
//                    <validation_pending> <mark_valids> <mark_invalids>
//                    <restart_requested>"  (raw IDF states)

#include "session_harness.h"

#include <fstream>
#include <iostream>
#include <sstream>

#if defined(NG_OTA_EXECUTOR_ESP)
#include "idf_shim.h"
#include "ota/ota_exec_esp.h"
#include "ota/sha256.h"
#endif
#if defined(NG_OTA_DEFERRED_VALIDATION)
#include "ota/ota_boot_esp.h"
#endif

#if defined(NG_E2E_CFG_PIPELINE)
// Issue #48 (test/baseline_e2e.py; R4 F7): the configuration lifecycle is the
// PRODUCTION code of the tree under test. The real ConfigHandler (command
// routing, ConfigValidate, the ConfigStore commit, its ACKs and the in-place
// provisioning) receives the Hub's commands from this MQTT client; main.cpp's
// stored-config load block, helloEvidence(), appReady(), onMqttConnected()
// and publishRuntimeStatus() (extracted verbatim by
// test/config_transition_extract.py, over the real camera config and
// CameraService) run in main.cpp's loop order through session_harness.h's
// application hooks and publish through this client. ConfigStore and the
// capture journal live in the Preferences shim, saved next to the journal
// store (<store>.prefs) after every command, so a new process is a cold boot.
// Stand-ins (simulated boundaries): hardware_info's body (the reduced
// hardware facts, NG_E2E_HARDWARE_JSON), Wi-Fi's address, the sensor drivers.
#include <Preferences.h>
#include "config/config_handler.h"
#include "core/board_profile.h"
#include "hardware/hardware_info.h"
void xReboot(bool cameraBoard);
void xLoop();
bool xHello(OtaHello::Evidence* e);
bool xAppReady();
void xConnected();
void xRuntimeStatus();
bool xSuperseded();  // ConfigIdentity::superseded(), false in a tree without the R4 F2 barrier
bool xRestartAfterFlush();  // main.cpp's connected restart condition, verbatim (R4c F2.2)
String HardwareInfo::topic() { return std::string("nodegarden/unprovisioned/") + H::kNode + "/hardware_info"; }
namespace CalibrationHandler {
bool handle(const String&, JsonDocument&, const String&) { return false; }
}  // namespace CalibrationHandler
#endif

#if defined(NG_OTA_EXECUTOR_ESP)
#include "ota/image_identity.h"
#endif

using namespace H;

#if !defined(NG_OTA_TEST_EXECUTOR)
#error "build with -DNG_OTA_TEST_EXECUTOR (the test-only executor of the E2E)"
#endif

namespace {

bool g_exec = false;           // the executor is bound (third argument)
std::vector<uint8_t> g_artifact;
std::string g_devicePath;      // the persistent device (fourth argument)
std::string g_candVer, g_candBuild;  // the artifact's NGFWID2 labels

#if defined(NG_OTA_EXECUTOR_ESP)
// The running partition as the shim says, with H(R): the artifact's when
// ota_1 holds it, else the fixed source stand-in (set by main).
bool runningCandidate() {
  return !g_devicePath.empty() && IdfShim::dev().running == 1 &&
         IdfShim::slot(1, static_cast<uint32_t>(g_artifact.size())) == g_artifact;
}

uint8_t apiState() {
  esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
  const esp_err_t e = esp_ota_get_state_partition(IdfShim::part(1 + IdfShim::dev().running), &st);
  if (e == ESP_ERR_NOT_FOUND) return OtaCodes::kImgNoEntry;
  if (e != ESP_OK) return OtaCodes::kImgError;
  switch (st) {
    case ESP_OTA_IMG_NEW: return OtaCodes::kOtaNew;
    case ESP_OTA_IMG_PENDING_VERIFY: return OtaCodes::kOtaPendingVerify;
    case ESP_OTA_IMG_VALID: return OtaCodes::kOtaValid;
    case ESP_OTA_IMG_INVALID: return OtaCodes::kOtaInvalid;
    case ESP_OTA_IMG_ABORTED: return OtaCodes::kOtaAborted;
    // As ota_evidence_esp.cpp: the shipped boot_app0.bin's record (issue #48).
    case ESP_OTA_IMG_UNDEFINED: return OtaCodes::kOtaUndefined;
    default: return OtaCodes::kImgError;
  }
}

// "NGFWID2|<ver>|<build>|..." of the artifact.
void candidateLabels() {
  const std::string a(g_artifact.begin(), g_artifact.end());
  const size_t p = a.find("NGFWID2|");
  if (p == std::string::npos) return;
  const size_t v = p + 8, b = a.find('|', v), e = b == std::string::npos ? b : a.find('|', b + 1);
  if (e == std::string::npos) return;
  g_candVer = a.substr(v, b - v);
  g_candBuild = a.substr(b + 1, e - b - 1);
}
#endif

std::string g_storePath;
enum class Fault { None, Fail, Torn } g_fault = Fault::None;
int g_failLeft = 0;            // Fail: writes still to fail
bool g_lossInEvidence = false;
bool g_evidenceUnread = false;
std::string g_budgetEvidence;

struct FileStore : OtaJournal::JournalStore {
  bool present[2] = {false, false};
  std::vector<uint8_t> val[2];
  static int index(const char* key) {
    return std::strcmp(key, OtaJournal::kKeyA) == 0 ? 0 : std::strcmp(key, OtaJournal::kKeyB) == 0 ? 1 : -1;
  }
  void load() {
    std::ifstream f(g_storePath);
    std::string line;
    for (int i = 0; i < 2 && std::getline(f, line); ++i) {
      present[i] = line != "-";
      val[i].clear();
      for (size_t k = 0; present[i] && k + 1 < line.size(); k += 2)
        val[i].push_back(static_cast<uint8_t>(std::stoul(line.substr(k, 2), nullptr, 16)));
    }
  }
  void save() const {
    std::ofstream f(g_storePath, std::ios::trunc);
    for (int i = 0; i < 2; ++i) f << (present[i] ? hexOf(val[i].data(), val[i].size()) : "-") << "\n";
  }
  OtaJournal::ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = index(key);
    if (i < 0 || !present[i]) return OtaJournal::ReadStatus::NotFound;
    if (val[i].size() > cap) return OtaJournal::ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return OtaJournal::ReadStatus::Ok;
  }
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = index(key);
    if (i < 0) return false;
    if (std::getenv("NG_E2E_STORE_UNCERTAIN") != nullptr) {
      // PB-7: a flash that answers every write UNCERTAIN, across boots (the
      // variable is inherited by every node process). Alternating torn bytes
      // so W5 can never prove the old record unchanged.
      const uint8_t pattern = present[i] && !val[i].empty() && val[i][0] == 0x5A ? 0xA5 : 0x5A;
      present[i] = true;
      val[i].assign(len, pattern);
      save();
      return false;
    }
    const Fault f = g_fault;
    if (f != Fault::Fail || --g_failLeft <= 0) g_fault = Fault::None;
    if (f == Fault::Fail) return false;
    present[i] = true;
    val[i].assign(buf, buf + len);
    if (f == Fault::Torn) val[i].assign(len, 0x5A);
    save();
    return f == Fault::None;
  }
} g_store;

struct CounterNonce : OtaCore::NonceSource {
  uint32_t n = 0;
  uint32_t seed = 1;
  bool draw(uint8_t out[16]) override {
    ++n;
    for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>((seed * 31 + n * 7 + i) % 251 + 1);
    return true;
  }
} g_nonce;

const uint32_t kImageLen = 1055952;
uint8_t g_runSha[32];

#if defined(NG_OTA_EXECUTOR_ESP)
// NG_E2E_SOURCE_IMAGE (issue #48, R4 F4): the USB install placed this image
// in ota_0, and the running identity is MEASURED from the simulated flash, as
// ota_evidence_esp.cpp measures it on the device (OtaImage::measure: header,
// segments, checksum, appended SHA-256; L and H(R) over [0, L)), with the
// version labels read from its NGFWID2 record. Nothing is fixed: a running
// slot whose bytes do not measure is identity unknown.
bool g_measureRunning = false;
std::string g_runVer, g_runBuild;
struct ShimFlashReader : OtaImage::FlashReader {
  uint32_t base = 0;
  bool read(uint32_t offset, uint8_t* buf, size_t n) override {
    const std::vector<uint8_t>& f = IdfShim::dev().flash;
    if (static_cast<size_t>(base) + offset + n > f.size()) return false;
    std::memcpy(buf, f.data() + base + offset, n);
    return true;
  }
};
void measureRunning(OtaJournal::NodeEvidence* e) {
  const esp_partition_t* p = IdfShim::part(1 + IdfShim::dev().running);
  ShimFlashReader r;
  r.base = p->address;
  static uint8_t chunk[1024];
  const OtaImage::Identity id = OtaImage::measure(r, p->size, chunk, sizeof chunk);
  if (id.result != OtaImage::Result::Ok) {
    e->running.identity_known = false;
    std::memset(e->running.sha256, 0, 32);
    e->running.len = 0;
    return;
  }
  std::memcpy(e->running.sha256, id.sha256, 32);
  e->running.len = id.len;
  const std::vector<uint8_t>& f = IdfShim::dev().flash;
  const std::string img(f.begin() + p->address, f.begin() + p->address + id.len);
  const size_t at = img.find("NGFWID2|");
  if (at != std::string::npos) {
    const size_t v = at + 8, b = img.find('|', v), end = b == std::string::npos ? b : img.find('|', b + 1);
    if (end != std::string::npos) {
      g_runVer = img.substr(v, b - v);
      g_runBuild = img.substr(b + 1, end - b - 1);
      e->platform.fw_version = g_runVer.c_str();
      e->platform.fw_build_hash = g_runBuild.c_str();
    }
  }
}
#endif

bool admissionEvidence(OtaJournal::NodeEvidence* e) {
  std::memset(e, 0, sizeof *e);
  e->running.slot = OtaJournal::kRunningOta0;
  e->running.img_state = OtaCodes::kOtaValid;
  e->running.identity_known = true;
  std::memcpy(e->running.sha256, g_runSha, 32);
  e->running.len = kImageLen;
  e->otadata.read_ok = true;
  std::memset(e->otadata.entry[0], 0xFF, 32);
  const uint32_t seq = 1, state = 2, crc = 0x4743989Au;  // VALID, crc(seq 1)
  for (int i = 0; i < 4; ++i) {
    e->otadata.entry[0][i] = static_cast<uint8_t>(seq >> (8 * i));
    e->otadata.entry[0][24 + i] = static_cast<uint8_t>(state >> (8 * i));
    e->otadata.entry[0][28 + i] = static_cast<uint8_t>(crc >> (8 * i));
  }
  std::memset(e->otadata.entry[1], 0xFF, 32);
#if defined(NG_OTA_EXECUTOR_ESP)
  if (g_exec) {  // the shim's otadata, observed now
    IdfShim::rawEntry(0, e->otadata.entry[0]);
    IdfShim::rawEntry(1, e->otadata.entry[1]);
  }
#endif
  e->platform.firmware_target = "esp32";
  e->platform.inactive_slot_size = 0x140000;
  e->platform.nvs_free_entries = 300;
  e->platform.rng = OtaJournal::Rng::RfBacked;
  e->platform.executor = OtaJournal::Executor::Absent;  // NgMqtt substitutes the build's
  e->platform.fw_version = "0.1.0";
  e->platform.fw_build_hash = "859c94d";
#if defined(NG_OTA_EXECUTOR_ESP)
  if (!g_devicePath.empty()) {  // Post-Boot: the device as booted
    e->running.slot = static_cast<uint8_t>(IdfShim::dev().running);
    e->running.img_state = apiState();
    if (g_measureRunning && !runningCandidate()) {
      measureRunning(e);  // R4 F4: the bytes installed in the running slot
    } else if (runningCandidate()) {
      OtaProtocol::Sha256 h;
      h.update(g_artifact.data(), g_artifact.size());
      h.finish(e->running.sha256);
      e->running.len = static_cast<uint32_t>(g_artifact.size());
      e->platform.fw_version = g_candVer.c_str();
      e->platform.fw_build_hash = g_candBuild.c_str();
    }
    if (IdfShim::dev().otadata_read_fail) {
      e->otadata.read_ok = false;
      std::memset(e->otadata.entry, 0, sizeof e->otadata.entry);
    }
    // The re-acceptance probe (pending-budget.log): the owner's evidence of
    // the running candidate reads as erased otadata + NOT_FOUND, while the
    // device stays PENDING_VERIFY.
    if (std::getenv("NG_E2E_BLANK_EVIDENCE") != nullptr && IdfShim::dev().running == 1) {
      e->otadata.read_ok = true;
      std::memset(e->otadata.entry, 0xFF, sizeof e->otadata.entry);
      e->running.img_state = OtaCodes::kImgNoEntry;
    }
    // PB-7: vary just the evidence at selection, leaving the device unchanged.
    if (g_budgetEvidence == "invalid") e->running.img_state = OtaCodes::kOtaInvalid;
    if (g_budgetEvidence == "duplicate") std::memcpy(e->otadata.entry[1], e->otadata.entry[0], 32);
    if (g_budgetEvidence == "different") e->running.sha256[31] ^= 1;
    if (g_budgetEvidence == "unknown" || std::getenv("NG_E2E_UNKNOWN_IMAGE") != nullptr) {
      e->running.identity_known = false;
      e->running.len = 0;
      std::memset(e->running.sha256, 0, 32);
    }
  }
#endif
  if (g_evidenceUnread) {
    e->running.identity_known = false;
    std::memset(e->running.sha256, 0, 32);
    e->running.len = 0;
    e->otadata.read_ok = false;
    std::memset(e->otadata.entry, 0, sizeof e->otadata.entry);
  }
  if (g_lossInEvidence) {
    // The link drops while the evidence is being collected (the Arduino
    // event task counts it; this task has not seen it yet).
    g_lossInEvidence = false;
    WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  }
  return true;
}

size_t g_printed = 0;
std::string g_cfgGen;

void flushPubs() {
  for (; g_printed < g_pubs.size(); ++g_printed)
    std::cout << "PUB " << g_pubs[g_printed].topic << " " << g_pubs[g_printed].payload << "\n";
  std::cout << "CLOCK " << g_hostMillis << "\n";
  std::cout << "END" << std::endl;
}

}  // namespace

// The hello's running evidence follows the device (Post-Boot runs).
static void refreshHelloEvidence() {
#if defined(NG_OTA_EXECUTOR_ESP)
  if (g_devicePath.empty()) return;
  OtaJournal::NodeEvidence ev;
  const bool loss = g_lossInEvidence;
  g_lossInEvidence = false;
  admissionEvidence(&ev);
  g_lossInEvidence = loss;
  g_ev.running_slot = ev.running.slot;
  g_ev.img_state = ev.running.img_state;
  g_ev.identity_known = ev.running.identity_known;
  std::memcpy(g_ev.app_sha256, ev.running.sha256, 32);
  g_ev.image_len = ev.running.len;
  g_ev.fw_version = ev.platform.fw_version;
  g_ev.fw_build_hash = ev.platform.fw_build_hash;
#endif
}

// This process's reset reason (§4.2.3 token): a restart the node requested
// is a software reset ("sw"); NG_E2E_RESET names another (e.g. "poweron").
static const char* resetSw() {
  const char* v = std::getenv("NG_E2E_RESET");
  return v != nullptr ? v : "sw";
}

// PB-2: the owner's local application readiness (main.cpp appReady): the
// configuration is stored and loaded, the configured runtime started. The
// hello reports `provisioned` / `cfg` from the same evidence; `app_fail`
// models a required service that did not start although the configuration
// is stored.
static bool g_appFail = false;
#if defined(NG_OTA_DEFERRED_VALIDATION)
static bool appReady() { return g_ev.provisioned && g_ev.has_cfg && !g_appFail; }
#endif

// PB-7: the RTC no-init restart budget, kept in a file next to the store
// across node processes (a restart keeps RTC memory; the test removes the
// file for a power-on).
static OtaRestartBudget::Cell g_budget;
static std::string budgetPath() { return g_storePath + ".rtc"; }
static void loadBudget() {
  std::ifstream f(budgetPath(), std::ios::binary);
  if (!f.read(reinterpret_cast<char*>(&g_budget), sizeof g_budget))
    std::memset(&g_budget, 0x5A, sizeof g_budget);
}
static void saveBudget() {
  std::ofstream f(budgetPath(), std::ios::binary | std::ios::trunc);
  f.write(reinterpret_cast<const char*>(&g_budget), sizeof g_budget);
}

#if defined(NG_OTA_DEFERRED_VALIDATION)
// The real ESP trial controls, observed through one seam: a Wi-Fi loss the
// event task counts while the T09 guards read the hardware (the reviewer's
// logs/wifi-during-observation.log), delivered at the end of that read.
static bool g_lossInObserve = false;
struct LossInObserve : OtaCore::BootControl {
  OtaCore::BootControl* inner = nullptr;
  void observe(OtaJournal::RunningEvidence* r, OtaJournal::OtadataEvidence* od) override {
    inner->observe(r, od);
    if (g_lossInObserve) {
      g_lossInObserve = false;
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
    }
  }
  bool markValid() override { return inner->markValid(); }
  bool rollbackPossible() override { return inner->rollbackPossible(); }
  void onRollbackHold() override { inner->onRollbackHold(); }
  bool rollback() override { return inner->rollback(); }
} g_bootSeam;
#endif

#if defined(NG_E2E_CFG_PIPELINE)
static std::string prefsPath() { return g_storePath + ".prefs"; }

// The hello's configuration part: exactly what main.cpp's helloEvidence()
// says (false: it sends no hello).
static bool pipelineCfg(OtaHello::Evidence* out) {
  OtaHello::Evidence x;
  std::memset(&x, 0, sizeof x);
  if (!xHello(&x)) return false;
  out->provisioned = x.provisioned;
  out->has_cfg = x.has_cfg;
  out->cfg_generation = x.cfg_generation;
  out->cfg_version = x.cfg_version;
  return true;
}

// setup(): the board, ConfigHandler (provisioned iff ConfigStore holds a
// configuration), the camera runtime; then loop() runs the load block, the
// MQTT connection and runtime_status through the harness hooks.
static void pipelineBoot() {
  Preferences::hostLoad(prefsPath());
  const bool camera = std::getenv("NG_E2E_CAMERA_BOARD") != nullptr;
  BoardProfile::begin(camera ? "bp_esp32cam" : "bp_devkit30");
  xReboot(camera);
  ConfigHandler::begin(kNode);
  NgMqtt::onMessage([](const String& t, const String& p) { ConfigHandler::handleMessage(t, p); });
  g_cfgEvidence = pipelineCfg;
  g_appLoad = xLoop;
  g_appRestartAfterFlush = xRestartAfterFlush;
  g_appConnected = xConnected;
  g_appAfter = xRuntimeStatus;
}
#endif

int main(int argc, char** argv) {
  if (argc < 3 || argc > 5) {
    std::cerr << "usage: admission_e2e_node <store file> <boot seed> [<artifact file> [<device file>]]\n";
    return 2;
  }
#if defined(NG_OTA_EXECUTOR_ESP)
  if (argc >= 4) {
    std::ifstream f(argv[3], std::ios::binary);
    g_artifact.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
    IdfShim::reset();
    g_exec = true;
  }
  if (argc == 5) {
    // Post-Boot: the same device across processes; this process is a boot.
    g_devicePath = argv[4];
    if (!IdfShim::load(g_devicePath)) {
      // First power-up: a loadable stand-in source image in ota_0 (placed,
      // not programmed) under otadata {1, VALID} / blank (a USB install).
      std::copy(g_artifact.begin(), g_artifact.end(), IdfShim::dev().flash.begin() + 0x10000);
      // NG_E2E_SOURCE_IMAGE (R4 F4): a distinct source application instead.
      if (const char* src = std::getenv("NG_E2E_SOURCE_IMAGE")) {
        std::ifstream f(src, std::ios::binary);
        const std::vector<uint8_t> s((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
        if (s.empty() || s.size() > 0x140000) {
          std::cout << "ERROR source image is " << s.size() << " bytes\n";
          return 2;
        }
        std::fill(IdfShim::dev().flash.begin() + 0x10000, IdfShim::dev().flash.begin() + 0x150000, 0xFF);
        std::copy(s.begin(), s.end(), IdfShim::dev().flash.begin() + 0x10000);
      }
      // NG_E2E_USB_OTADATA: the otadata partition exactly as a USB install
      // wrote it (issue #48: the shipped boot_app0.bin, or the erased
      // partition); the pinned bootloader model below then runs over it.
      if (const char* usb = std::getenv("NG_E2E_USB_OTADATA")) {
        std::ifstream f(usb, std::ios::binary);
        const std::vector<uint8_t> o((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
        if (o.size() != 0x2000) {
          std::cout << "ERROR usb otadata is " << o.size() << " bytes\n";
          return 2;
        }
        std::copy(o.begin(), o.end(), IdfShim::dev().flash.begin() + 0xE000);
      }
    }
    candidateLabels();
    g_measureRunning = std::getenv("NG_E2E_SOURCE_IMAGE") != nullptr;
    if (IdfShim::bootloaderBoot() < 0) std::cout << "ERROR no slot loads\n";
    IdfShim::save(g_devicePath);
  }
  if (g_exec) IdfShim::dev().http.body = g_artifact;
#else
  if (argc >= 4) {
    std::cerr << "built without NG_OTA_EXECUTOR_ESP\n";
    return 2;
  }
#endif
  g_storePath = argv[1];
  const uint32_t seed = static_cast<uint32_t>(std::stoul(argv[2]));
  g_rng.counter = seed * 1000 + 1;  // a new boot draws a new boot_id
  g_nonce.seed = seed;
  for (int i = 0; i < 32; ++i) g_runSha[i] = static_cast<uint8_t>(0xA0 + i);
  g_store.load();
  loadBudget();
  boot(true);
  g_ev.identity_known = true;  // the hello reports the same H(R)
  std::memcpy(g_ev.app_sha256, g_runSha, 32);
  g_ev.image_len = kImageLen;
#if defined(NG_E2E_CFG_PIPELINE)
  pipelineBoot();
#endif
  NgMqtt::OtaPorts ports;
  ports.store = &g_store;
  ports.rng = &g_nonce;
  ports.evidence = admissionEvidence;
  ports.restart_budget = &g_budget;
#if defined(NG_OTA_EXECUTOR_ESP)
  if (g_exec) ports.executor = &OtaExecEsp::transfer("esp32");
#endif
#if defined(NG_OTA_DEFERRED_VALIDATION)
  if (!g_devicePath.empty()) {
    OtaJournal::NodeEvidence ev;
    admissionEvidence(&ev);
    g_bootSeam.inner = &OtaBootEsp::control(ev.running);
    ports.boot = &g_bootSeam;
    ports.reset_reason = resetSw;
    ports.app_ready = appReady;
#if defined(NG_E2E_CFG_PIPELINE)
    ports.app_ready = xAppReady;  // R4 F7: main.cpp's production readiness
#endif
  }
#endif
#if defined(NG_E2E_CFG_PIPELINE)
#if !defined(NG_E2E_NO_AUTHORITY_HOLD)  // a tree before R4 F2 has no such port
  ports.authority_hold = xSuperseded;  // as main.cpp binds ConfigIdentity::superseded (R4 F2)
#endif
#endif
  refreshHelloEvidence();
#if defined(NG_OTA_EXECUTOR_ESP)
  // Read faults of THIS boot's early observation (beginOta reads it before
  // any command): the API state answers NOT_FOUND N times (-1: always), the
  // app's raw otadata read fails.
  if (const char* v = std::getenv("NG_E2E_STATE_READ_FAIL")) IdfShim::dev().state_read_fail = std::atoi(v);
  if (std::getenv("NG_E2E_OTADATA_READ_FAIL") != nullptr) IdfShim::dev().otadata_read_fail = true;
#endif
  if (!NgMqtt::beginOta(ports)) std::cout << "ERROR beginOta\n";
  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream in(line);
    std::string cmd;
    in >> cmd;
    refreshHelloEvidence();
    if (cmd == "establish") {
      establish();
    } else if (cmd == "pump_only") {  // pause after the pump, before the next validation unit
      NgMqtt::loop();
      collect();
    } else if (cmd == "service_only") {  // a Wi-Fi loss may precede its retirement on the next loop
      NgMqtt::serviceExecution();
    } else if (cmd == "one") {  // one pass of main.cpp's loop
      loopBody();
      collect();
    } else if (cmd == "iter") {
      int n = 1;
      in >> n;
      for (int i = 0; i < n; ++i) appIteration();
    } else if (cmd == "advance") {
      unsigned long ms = 0;
      in >> ms;
      advance(static_cast<uint32_t>(ms));
      appIteration();
    } else if (cmd == "deliver") {
      std::string topic, payload;
      in >> topic;
      std::getline(in, payload);
      if (!payload.empty() && payload[0] == ' ') payload.erase(0, 1);
      deliver(topic, payload);
    } else if (cmd == "mqtt_drop") {
      s_mqtt.io.up = false;
    } else if (cmd == "wifi_down") {
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
    } else if (cmd == "wifi_up") {
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    } else if (cmd == "cfg") {
      in >> g_cfgGen;
      g_ev.provisioned = true;
      g_ev.has_cfg = true;
      g_ev.cfg_generation = g_cfgGen.c_str();
    } else if (cmd == "acks") {
      int on = 1;
      in >> on;
      g_brokerAcks = on != 0;
    } else if (cmd == "ackall") {
      g_brokerAcks = true;
      while (!g_withheld.empty()) puback(g_withheld.front());
      appIteration();
#if defined(NG_E2E_CFG_PIPELINE)
    } else if (cmd == "cfgfault") {  // ConfigStore's NVS (issue #48, R4e): the next commit's active_slot write
      std::string f;
      in >> f;
      // uncertain      written, reported failed;
      // failed         not written, reported failed;
      // uncertain_old  not written, and the store then cannot be opened to
      //                read the pointer back (the two opens after it fail);
      // none           no fault.
      Preferences::hostFault("active_slot", f == "uncertain"       ? Preferences::Fault::WriteReportFail
                                            : f == "failed" ||
                                                      f == "uncertain_old" ? Preferences::Fault::FailNoWrite
                                                                           : Preferences::Fault::None);
      Preferences::hostReadFault(f == "uncertain_old" ? "@begin" : "", f == "uncertain_old" ? 2 : 0, "active_slot");
    } else if (cmd == "cfgreadfault") {  // the slot active_slot selects cannot be read back once (Codex R4d)
      Preferences prefs;
      prefs.begin("ng_cfg", true);
      const bool a = prefs.getString("active_slot", "") == "a";
      prefs.end();
      Preferences::hostReadFault(a ? "config_b" : "config_a", 1, "active_slot");
    } else if (cmd == "filters") {  // the broker's subscriptions of the current connection
      std::cout << "SUBS";
      for (const auto& f : g_subActive)
        if (f.first == s_mqtt.io.socket) std::cout << " " << f.second;
      std::cout << "\n";
#endif
    } else if (cmd == "fault") {
      std::string f;
      in >> f;
      int n = 1;
      in >> n;
      g_fault = f == "fail" ? Fault::Fail : f == "torn" ? Fault::Torn : Fault::None;
      g_failLeft = n < 1 ? 1 : n;
    } else if (cmd == "loss_in_evidence") {
      g_lossInEvidence = true;
#if defined(NG_E2E_CFG_PIPELINE)
    } else if (cmd == "reconnect_status") {  // onMqttConnected(): forces runtime_status
      xConnected();
      appIteration();
#endif
    } else if (cmd == "uncfg") {  // the configuration was lost: hello reports it, not ready
      g_ev.provisioned = false;
      g_ev.has_cfg = false;
    } else if (cmd == "app_fail") {  // configured, but a required service did not start
      in >> g_appFail;
    } else if (cmd == "budget_evidence") {
      in >> g_budgetEvidence;
    } else if (cmd == "budget") {
      std::cout << "BUDGET " << OtaRestartBudget::used(g_budget) << " " << (NgMqtt::otaStorageHold() ? 1 : 0) << "\n";
#if defined(NG_OTA_DEFERRED_VALIDATION)
    } else if (cmd == "readloss") {  // one validation unit whose guard read sees a Wi-Fi loss
      g_lossInObserve = true;
      NgMqtt::serviceExecution();
      g_lossInObserve = false;
      collect();
#endif
    } else if (cmd == "evidence") {
      std::string e;
      in >> e;
      g_evidenceUnread = e == "unread";
    } else if (cmd == "journal") {
      const OtaJournal::Journal& j = *NgMqtt::otaJournal();
      OtaJournal::RunningEvidence run;
      OtaJournal::NodeEvidence ev;
      const bool loss = g_lossInEvidence, unread = g_evidenceUnread;
      g_lossInEvidence = g_evidenceUnread = false;  // an observation for printing only
      admissionEvidence(&ev);
      g_lossInEvidence = loss;
      g_evidenceUnread = unread;
      run = ev.running;
      const OtaJournal::DerivedState d = OtaJournal::deriveState(j, run);
      const OtaJournal::Record* r = OtaJournal::selectedRecord(j);
      std::cout << "JOURNAL " << OtaJournal::journalStateToken(d.state) << " " << (unsigned)d.phase << " "
                << (r ? r->hw_op_seq : 0) << " " << (r ? r->record_seq : 0) << "\n";
#if defined(NG_OTA_EXECUTOR_ESP)
    } else if (cmd == "shim") {
      std::string k, v;
      in >> k >> v;
      IdfShim::Device& d = IdfShim::dev();
      if (k == "drop_at") d.http.drop_at = std::stol(v);
      else if (k == "eof_at") d.http.eof_at = std::stol(v);
      else if (k == "gap_ms") d.http.gap_ms = static_cast<uint32_t>(std::stoul(v));
      else if (k == "connect_ms") d.http.connect_ms = static_cast<uint32_t>(std::stoul(v));
      else if (k == "dns_ms") {
        d.http.dns = IdfShim::Http::Dns::Later;
        d.http.dns_ms = static_cast<uint32_t>(std::stoul(v));
      } else if (k == "dns") d.http.dns = v == "never" ? IdfShim::Http::Dns::Never
                                           : v == "fail" ? IdfShim::Http::Dns::Fail
                                                         : IdfShim::Http::Dns::Now;
      else if (k == "write_fail_at") d.write_fail_at = std::stol(v);
      else if (k == "end_fail") d.end_fail = v == "1";
      else if (k == "unbootable0") d.unbootable[0] = v == "1";
      else if (k == "unbootable_0") {  // as unbootable_1: a device property, kept across boots
        d.unbootable[0] = v == "1";
        d.dirty = true;
      }
      else if (k == "set_boot")
        d.set_boot = v == "error"   ? IdfShim::SetBoot::ErrorNoWrite
                     : v == "lost"  ? IdfShim::SetBoot::OkNoWrite
                     : v == "erase" ? IdfShim::SetBoot::EraseOnly
                     : v == "foreign" ? IdfShim::SetBoot::ForeignSeq
                                      : IdfShim::SetBoot::Normal;
      else if (k == "mark_valid" || k == "mark_invalid")
        (k == "mark_valid" ? d.mark_valid : d.mark_invalid) =
            v == "error"   ? IdfShim::Rewrite::ErrorNoWrite
            : v == "lost"  ? IdfShim::Rewrite::OkNoWrite
            : v == "erase" ? IdfShim::Rewrite::EraseOnly
            : v == "after" ? IdfShim::Rewrite::ErrorAfterWrite
                           : IdfShim::Rewrite::Normal;
      else if (k == "unbootable_1") {
        d.unbootable[1] = v == "1";
        d.dirty = true;  // a device property: kept across boots
      }
      else if (k == "otadata_read_fail") d.otadata_read_fail = v == "1";
      else if (k == "state_read_fail") d.state_read_fail = std::stoi(v);
      else std::cout << "ERROR unknown knob " << k << "\n";
    } else if (cmd == "boot") {
      const IdfShim::Device& d = IdfShim::dev();
      uint8_t e0[32], e1[32];
      IdfShim::rawEntry(0, e0);
      IdfShim::rawEntry(1, e1);
      auto u32 = [](const uint8_t* p) {
        return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
               static_cast<uint32_t>(p[3]) << 24;
      };
      std::cout << "BOOT " << d.running << " " << u32(e0) << " " << u32(e0 + 24) << " " << u32(e1) << " "
                << u32(e1 + 24) << " " << (NgMqtt::validationPending() ? 1 : 0) << " " << d.mark_valids << " "
                << d.mark_invalids << " " << (d.restart_requested ? 1 : 0) << "\n";
    } else if (cmd == "exec") {
      const IdfShim::Device& d = IdfShim::dev();
      const int dest = 1 - d.running;
      const bool match = !g_artifact.empty() &&
                         IdfShim::slot(dest, static_cast<uint32_t>(g_artifact.size())) == g_artifact;
      std::cout << "EXEC " << d.begins << " " << d.set_boots << " " << d.otadata_writes << " "
                << d.programmed[1 + d.running] << " " << (match ? 1 : 0) << " "
                << (NgMqtt::sessionRestartWanted() ? 1 : 0) << " " << static_cast<int>(g_restart) << " "
                << g_restartPasses << " " << d.http.blocking << " " << (s_core.halted() ? 1 : 0) << " "
                << (WifiManager::connected() ? 1 : 0) << "\n";
#endif
    } else if (cmd == "fence") {
      // R4c F2.1: the Core's RAM fence verdict for the live session and the
      // association record's durable fence flags (the record hello reports
      // as assoc: SELECTED / DEGRADED / INITIALIZING; -1 without one).
      const OtaJournal::Journal& j = *NgMqtt::otaJournal();
      int flags = -1;
      if (j.sel.holder != OtaJournal::Holder::None &&
          (j.sel.state == OtaJournal::State::Selected || j.sel.state == OtaJournal::State::Degraded ||
           j.sel.state == OtaJournal::State::Initializing))
        flags = j.key[j.sel.holder == OtaJournal::Holder::B ? 1 : 0].rec.life_flags &
                (OtaJournal::kLifeFenceRegression | OtaJournal::kLifeFenceConflict);
      std::cout << "FENCE " << static_cast<unsigned>(s_core.ramFence(s_session.session())) << " " << flags << "\n";
    } else if (cmd == "counters") {
      const OtaCore::Counters c = s_core.counters();
      std::cout << "COUNTERS " << c.inconsistent << " " << c.receipt_ignored << " " << c.authorize_ignored << "\n";
    } else if (cmd == "state") {
      std::cout << "STATE " << OtaSession::stateName(NgMqtt::sessionState()) << " "
                << s_session.session().conn.conn_seq << " " << (NgMqtt::sessionRestartWanted() ? 1 : 0) << "\n";
    } else if (!cmd.empty()) {
      std::cout << "ERROR unknown command " << cmd << "\n";
    }
#if defined(NG_OTA_EXECUTOR_ESP)
    if (!g_devicePath.empty() && IdfShim::dev().dirty) IdfShim::save(g_devicePath);
#endif
    saveBudget();
#if defined(NG_E2E_CFG_PIPELINE)
    Preferences::hostSave(prefsPath());
#endif
    flushPubs();
  }
  return 0;
}
