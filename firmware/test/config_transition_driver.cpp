// The configuration transition barrier (issue #48, R4 F2) and full-length
// generation validation of incoming commands (R4 F5), over the PRODUCTION
// configuration path: the real ConfigHandler, ConfigStore, ConfigValidate,
// BoardProfile and ConfigIdentity, and main.cpp / camera_runtime.cpp code
// extracted verbatim (test/config_transition_extract.py builds it).
//
// Reproduces Codex R4 F2: G1 applied, G2 committed on the provisioned topic
// (ACK applied, restart pending), then a stale G1 camera command inside the
// restart flush window. The corrected tree refuses it without a capture and
// starts no other identity-bound work until the restart; after the reboot
// G2 is the identity.
#include <ArduinoJson.h>

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "config/config_handler.h"
#include "config/config_identity.h"
#include "config/config_store.h"
#include "core/board_profile.h"
#include "ota/journal_state.h"
#include "ota/ota_hello.h"
#include "ota/protocol_v1.h"

// A tree without the R4 F2 barrier (the R1-R3 tree, run to reproduce the
// finding) has no SUPERSEDED(); it reads false there.
#if defined(CT_NO_BARRIER)
#define SUPERSEDED() false
#else
#define SUPERSEDED() ConfigIdentity::superseded()
#endif

#include <Preferences.h>

#include "config/calibration_store.h"

// ── provided by the extracted unit ──────────────────────────────────────
struct XPub {
  std::string topic, payload;
};
std::vector<XPub>& xPubs();
void xReboot(bool cameraBoard);
void xLoop();
bool xHello(OtaHello::Evidence* e);
bool xAppReady();
void xConnected();
void xRuntimeStatus();
void xAdvance(unsigned long ms);
size_t xSchedulerEntries();

namespace {

const char* const G1 = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
const char* const G2 = "gen_1f00d5e6a7b8c9d0e1f2a3b4c5d6e7f8";
const char* const G3 = "gen_3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a";
const std::string kNode = "3c71bf";
const std::string kUnprov = "nodegarden/unprovisioned/" + kNode + "/cmd";
const std::string kProv = "nodegarden/" + kNode + "/cmd";

int g_checks = 0, g_failures = 0;
void check(bool ok, const std::string& id, const std::string& what) {
  ++g_checks;
  if (!ok) ++g_failures;
  std::printf("%s %s: %s\n", ok ? "PASS" : "FAIL", id.c_str(), what.c_str());
}

bool lastStatus(JsonDocument& out);

// A boot: setup() (BoardProfile, ConfigHandler::begin from NVS, camera
// runtime) then loop()'s stored-config load block.
void boot() {
  xReboot(true);
  BoardProfile::begin("bp_esp32cam");
  CalibrationStore::begin();  // setup(): the stored coefficients (R4c F2.4)
  ConfigHandler::begin(kNode);
  xLoop();
}

// One command on the provisioned topic; its status ACK parsed (false: none,
// or not valid JSON).
bool deliver(const std::string& payload, JsonDocument& ack) {
  xPubs().clear();
  ConfigHandler::handleMessage(kProv, payload);
  return lastStatus(ack);
}
std::string str(JsonDocument& d, const char* k) { return d[k].is<const char*>() ? d[k].as<const char*>() : "<none>"; }
std::string calCommand(const char* cmd, const std::string& id, const std::string& extra = "") {
  return std::string("{\"cmd\":\"") + cmd + "\",\"command_id\":\"" + id + "\",\"device\":\"soil\"" + extra + "}";
}
std::string coefficients() {
  const CalibrationStore::Coeff c = CalibrationStore::get("soil");
  if (!c.calibrated) return "none";
  char b[48];
  std::snprintf(b, sizeof b, "%.1f/%.1f", c.slope, c.offset);
  return b;
}

// A production-valid configuration (ConfigValidate: a real sensor device;
// camera:null is "no camera").
std::string config(const std::string& genMember, uint32_t version, const std::string& id,
                   const char* camera = "null") {
  return "{\"cmd\":\"config\",\"command_id\":\"" + id + "\",\"node_generation\":" + genMember +
         ",\"config_version\":" + std::to_string(version) +
         ",\"power_policy\":\"wired\",\"devices\":{\"soil\":{\"type\":\"ds18b20\",\"pin\":4}},"
         "\"intervals\":{\"soil\":60},\"camera\":" + camera + "}";
}
std::string q(const std::string& s) { return "\"" + s + "\""; }
// The production store's NVS view (ng_cfg), read directly through the shim.
std::string slotBytes(const char* key) {
  Preferences prefs;
  prefs.begin("ng_cfg", true);
  const String v = prefs.getString(key, "");
  prefs.end();
  return std::string(v.c_str(), v.length());
}
std::string inactiveSlotKey() { return slotBytes("active_slot") == "a" ? "config_b" : "config_a"; }

// The last publication on a status topic, parsed.
bool lastStatus(JsonDocument& out) {
  for (auto it = xPubs().rbegin(); it != xPubs().rend(); ++it) {
    if (it->topic.size() >= 7 && it->topic.compare(it->topic.size() - 7, 7, "/status") == 0)
      return !deserializeJson(out, it->payload);
  }
  return false;
}
size_t count(const char* suffix) {
  size_t n = 0;
  for (const XPub& p : xPubs())
    if (p.topic.size() >= std::strlen(suffix) &&
        p.topic.compare(p.topic.size() - std::strlen(suffix), std::string::npos, suffix) == 0)
      ++n;
  return n;
}

int g_cmd = 0;
// A camera_capture command as delivered (the generation member raw JSON).
std::string camera(const std::string& genMember) {
  xAdvance(600000);  // any earlier frame has left the capture cache
  xPubs().clear();
  const std::string id = "cam" + std::to_string(++g_cmd);
  ConfigHandler::handleMessage(kProv, "{\"cmd\":\"camera_capture\",\"command_id\":\"" + id +
                                          "\",\"node_generation\":" + genMember + "}");
  JsonDocument ack;
  if (!lastStatus(ack)) return "no_ack";
  const std::string status = ack["status"] | "";
  if (status == "captured") return count("/camera") == 1 ? "captured" : "captured_without_event";
  return std::string(ack["reason"] | "?") + (count("/camera") == 0 ? "" : "+event");
}

OtaProtocol::Parsed g_scratch;
char g_buf[OtaHello::kHelloCap + 64];
std::string hello() {
  OtaHello::Evidence ev;
  std::memset(&ev, 0, sizeof ev);
  if (!xHello(&ev)) return "withheld";
  OtaJournal::Session s;
  std::memset(&s, 0, sizeof s);
  s.conn.conn_seq = 1;
  for (int i = 0; i < 16; ++i) s.conn.boot_id[i] = s.conn.session_nonce[i] = uint8_t(0x20 + i);
  ev.journal.state = OtaJournal::JournalState::Absent;
  const size_t n = OtaHello::encode(s, 1, OtaHello::Reason::Connect, nullptr, ev, g_buf, sizeof g_buf, g_scratch);
  if (n == 0) return "encode_fail";
  JsonDocument doc;
  deserializeJson(doc, g_buf, n);
  if (doc["cfg"].isNull()) return doc["provisioned"].as<bool>() ? "no_cfg" : "unprovisioned";
  return std::string(doc["cfg"]["node_generation"].as<const char*>()) + "/" +
         std::to_string(doc["cfg"]["config_version"].as<uint32_t>());
}
std::string runtimeStatus() {
  xPubs().clear();
  xConnected();  // forces runtime_status, as a (re)connect does
  for (const XPub& p : xPubs())
    if (p.topic.find("/runtime_status") != std::string::npos) {
      JsonDocument d;
      deserializeJson(d, p.payload);
      return d["node_generation"] | "-";
    }
  return "withheld";
}

}  // namespace

int main() {
  // ── 1. initial provisioning under G1 (unprovisioned topic, in place) ──
  boot();
  check(!ConfigHandler::isProvisioned() && hello() == "unprovisioned", "T1", "factory-fresh: unprovisioned");
  xPubs().clear();
  ConfigHandler::handleMessage(kUnprov, config(q(G1), 1793600100u, "c1"));
  JsonDocument ack;
  check(lastStatus(ack) && std::string(ack["status"] | "") == "applied" && !ack["restart"].as<bool>() &&
            ConfigStore::currentVersion() == 1793600100u && !ConfigHandler::restartPending(),
        "T2", "initial G1 config: validated, committed, ACK applied restart=false, no restart");
  xLoop();
  const std::string g1v = std::string(G1) + "/1793600100";
  check(xAppReady() && hello() == g1v && runtimeStatus() == G1, "T3",
        "G1 applied in place: ready, hello cfg G1, runtime_status G1");
  // camera:null: current-generation commands reach CameraService.
  check(camera(q(G1)) == "camera_not_ready", "T4", "camera:null under G1: G1 command -> camera_not_ready");

  // A camera configuration (live reconfig, then reboot) so captures are possible.
  xPubs().clear();
  ConfigHandler::handleMessage(kProv, config(q(G1), 1793600101u, "c2",
                                             "{\"snapshot_interval\":900,\"snapshot_resolution\":\"svga\"}"));
  check(ConfigHandler::restartPending() && SUPERSEDED(), "T5",
        "G1 camera config on the provisioned topic: restart pending, running config superseded");
  boot();
  check(xAppReady() && hello() == std::string(G1) + "/1793600101" && camera(q(G1)) == "captured", "T6",
        "after the reboot: G1 camera config applied, G1 command captured");

  // ── 2. the G1 -> G2 transition (Codex R4 F2) ──
  xPubs().clear();
  ConfigHandler::handleMessage(kProv, config(q(G2), 1793600200u, "c3",
                                             "{\"snapshot_interval\":900,\"snapshot_resolution\":\"svga\"}"));
  check(lastStatus(ack) && std::string(ack["status"] | "") == "applied" && ack["restart"].as<bool>() &&
            std::string(ack["node_generation"] | "") == G2 && ConfigStore::currentVersion() == 1793600200u,
        "F2-1", "G2 committed durably; ACK applied restart=true carries G2 (delivered by the flush)");
  check(ConfigHandler::restartPending() && SUPERSEDED(), "F2-2",
        "restart pending; the G1 runtime is superseded");
  // The flush window: up to ten more pumps, each may deliver a command.
  bool noCapture = true;
  for (int pump = 0; pump < 10; ++pump) {
    const std::string stale = camera(q(G1));
    const std::string early = camera(q(G2));
    if (stale != "invalid_command" || early != "invalid_command") noCapture = false;
  }
  check(noCapture, "F2-3",
        "flush window x10: stale G1 and premature G2 camera commands rejected invalid_command, no capture, "
        "no camera event, no captured ACK");
  check(hello() == "withheld", "F2-4", "no hello under the superseded configuration (neither G1 nor G2)");
  check(runtimeStatus() == "withheld", "F2-5", "no runtime_status under the superseded configuration");
  check(!xAppReady(), "F2-6", "appReady() false: no trial confirmation under the superseded configuration");
  check(SUPERSEDED() && !ConfigIdentity::effective().known, "F2-7",
        "new OTA work held (OtaPorts::authority_hold = ConfigIdentity::superseded): no T01/T02/baseline "
        "(T16 and the other safety rows of existing work run: baseline_e2e.py F2.1)");
  xLoop();
  check(!ConfigIdentity::effective().known && hello() == "withheld", "F2-8",
        "G2 is not adopted before the restart (load block and adopt() change nothing)");
  ConfigIdentity::adopt(ConfigIdentity::fromCommitted(
      "{\"config_version\":1793600200,\"node_generation\":\"" + std::string(G2) + "\"}", 1793600200u));
  check(!ConfigIdentity::effective().known, "F2-9", "an explicit adopt() of G2 changes nothing until the restart");

  // ── 3. the controlled restart: G2 is the identity ──
  boot();
  const std::string g2v = std::string(G2) + "/1793600200";
  check(!ConfigHandler::restartPending() && !SUPERSEDED(), "F2-10", "rebooted: nothing pending");
  check(xAppReady() && hello() == g2v && runtimeStatus() == G2, "F2-11",
        "under G2: ready, hello cfg G2, runtime_status G2");
  check(camera(q(G1)) == "invalid_command", "F2-12", "under G2: the stale G1 command is refused");
  check(camera(q(G2)) == "captured", "F2-13", "under G2: a G2 command captures and announces");

  // ── 4. a late initial-topic delivery after this boot applied a config ──
  xPubs().clear();
  ConfigHandler::handleMessage(kUnprov, config(q(G3), 1793600300u, "c4"));
  check(lastStatus(ack) && ack["restart"].as<bool>() && ConfigHandler::restartPending() &&
            SUPERSEDED() && camera(q(G2)) == "invalid_command",
        "F2-14", "initial-topic commit after the boot applied G2: superseded, restart pending, G2 refused");
  boot();
  check(hello() == std::string(G3) + "/1793600300", "F2-15", "after the reboot: G3");

  // ── 5. R4 F5 on the command path ──
  const std::string g3nul = "\"" + std::string(G3) + "\\u0000abc\"";
  check(camera(g3nul) == "invalid_command", "F5-1",
        "camera command with G3 + NUL + trailing data: refused (whole-length comparison)");
  check(camera(q(G3)) == "camera_not_ready", "F5-2",
        "camera command with exactly G3: authorized (camera:null -> camera_not_ready)");
  xPubs().clear();
  ConfigHandler::handleMessage(kProv, config(g3nul, 1793600400u, "c5"));
  check(lastStatus(ack) && std::string(ack["reason"] | "") == "invalid_node_generation" &&
            ack["node_generation"].isNull() && ConfigStore::currentVersion() == 1793600300u &&
            !ConfigHandler::restartPending() && !SUPERSEDED(),
        "F5-3", "config with G3 + NUL + trailing data: rejected invalid_node_generation, not committed, "
                "no truncated echo, nothing superseded");
  for (const char* bad : {"\"g1\"", "\"GEN_3A3A3A3A3A3A3A3A3A3A3A3A3A3A3A3A\"", "5", "\"\""}) {
    xPubs().clear();
    ConfigHandler::handleMessage(kProv, config(bad, 1793600401u, "c6"));
    check(lastStatus(ack) && std::string(ack["reason"] | "") == "invalid_node_generation" &&
              ConfigStore::currentVersion() == 1793600300u,
          std::string("F5-4 ") + bad, "malformed node_generation: rejected, not committed");
  }
  JsonDocument stored;
  String json;
  uint32_t ver = 0;
  check(ConfigStore::load(json, ver) && !deserializeJson(stored, json) &&
            ConfigIdentity::fromCommitted(stored, ver).known &&
            ConfigIdentity::fromCommitted(stored, ver).nodeGeneration == G3,
        "F5-5", "the committed document round-trips (serializeJson -> ConfigStore -> deserializeJson): G3");

  // ── 6. what the validator accepts (R4 F7 input to the E2E) ──
  xPubs().clear();
  ConfigHandler::handleMessage(kProv, "{\"cmd\":\"config\",\"command_id\":\"c7\",\"node_generation\":\"" +
                                          std::string(G3) +
                                          "\",\"config_version\":1793600500,\"power_policy\":\"wired\","
                                          "\"devices\":{},\"intervals\":{},\"camera\":null}");
  check(lastStatus(ack) && std::string(ack["reason"] | "") == "no_devices_or_camera", "V-1",
        "camera:null without a sensor device is not a valid configuration (no_devices_or_camera)");

  // ── 7. R4c F2.3: commit durability, the production store over the Preferences adapter ──
  boot();
  const std::string g3cur = std::string(G3) + "/1793600300";
  check(hello() == g3cur && !ConfigHandler::restartPending(), "F2.3-0", "a boot under G3 / 1793600300");
  // a) the inactive slot write fails
  Preferences::hostFault("config_a", Preferences::Fault::FailNoWrite);
  Preferences::hostFault("config_b", Preferences::Fault::FailNoWrite);
  bool parsed = deliver(config(q(G1), 1793600600u, "slot"), ack);
  Preferences::hostFault("config_a", Preferences::Fault::None);
  Preferences::hostFault("config_b", Preferences::Fault::None);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_failed" &&
            !ConfigHandler::restartPending() && !SUPERSEDED() && hello() == g3cur,
        "F2.3-1", "inactive slot write fails: rejected nvs_write_failed, nothing superseded, no restart");
  boot();
  check(hello() == g3cur, "F2.3-1r", "after a reboot: G3 / 1793600300 still applied");
  // b) the final active_slot write fails (Codex R4b: ACKed applied, reboot loaded the old one)
  Preferences::hostFault("active_slot", Preferences::Fault::FailNoWrite);
  parsed = deliver(config(q(G1), 1793600601u, "pointer"), ack);
  Preferences::hostFault("active_slot", Preferences::Fault::None);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_failed" &&
            !ConfigHandler::restartPending() && !SUPERSEDED() && hello() == g3cur &&
            ConfigStore::currentVersion() == 1793600300u,
        "F2.3-2", "active_slot write fails: rejected nvs_write_failed (not applied), the previous configuration "
                  "still selected, nothing superseded, no restart (ACK " + str(ack, "status") + ")");
  boot();
  check(hello() == g3cur, "F2.3-2r", "after a reboot: the previous configuration (G3 / 1793600300) runs");
  // c) active_slot written, but the write reports failure: the outcome is unknown to the handler
  Preferences::hostFault("active_slot", Preferences::Fault::WriteReportFail);
  parsed = deliver(config(q(G1), 1793600602u, "uncertain"), ack);
  Preferences::hostFault("active_slot", Preferences::Fault::None);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_uncertain" &&
            ConfigHandler::restartPending() && SUPERSEDED() && hello() == "withheld",
        "F2.3-3", "a reported failure after which the store selects the new configuration: not ACKed applied, "
                  "the running one superseded, restart pending");
  boot();
  check(hello() == std::string(G1) + "/1793600602" && xAppReady(), "F2.3-3r",
        "after the restart the hello reports what the boot path loaded (G1 / 1793600602)");
  // c') active_slot reports success but the write was lost: only the read-back sees it
  const std::string g1cur = std::string(G1) + "/1793600602";
  Preferences::hostFault("active_slot", Preferences::Fault::ReportOkNoWrite);
  parsed = deliver(config(q(G3), 1793600605u, "lost"), ack);
  Preferences::hostFault("active_slot", Preferences::Fault::None);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_failed" &&
            !ConfigHandler::restartPending() && !SUPERSEDED() && hello() == g1cur,
        "F2.3-5", "active_slot write reported ok but lost: the read-back shows the previous selection, "
                  "rejected nvs_write_failed, nothing superseded (ACK " + str(ack, "status") + ")");
  boot();
  check(hello() == g1cur, "F2.3-5r", "after a reboot: still G1 / 1793600602");
  // e) R4e (Codex R4d): active_slot now selects the new slot, but reading that slot back fails once,
  // so load() falls back to the other slot, i.e. the previous configuration. Not evidence that nothing
  // changed: the pointer moved, and the next boot applies the new configuration.
  const std::string inactive = inactiveSlotKey();
  Preferences::hostReadFault(inactive, 1, "active_slot");
  parsed = deliver(config(q(G3), 1793600603u, "readback"), ack);
  const int readFaultLeft = Preferences::hostReadFaultsLeft();
  Preferences::hostReadFault("", 0);
  check(parsed && readFaultLeft == 0 && str(ack, "status") == "rejected" &&
            str(ack, "reason") == "nvs_write_uncertain" && ConfigHandler::restartPending() && SUPERSEDED() &&
            hello() == "withheld" && !xAppReady(),
        "F2.3-6", "the newly selected slot cannot be read back (load() returns the previous one): uncertain, "
                  "not nvs_write_failed; the running configuration superseded, not ready, restart pending (ACK " +
                      str(ack, "status") + "/" + str(ack, "reason") + ")");
  boot();
  check(hello() == std::string(G3) + "/1793600603" && xAppReady(), "F2.3-6r",
        "after the restart: the boot path applies the newly selected G3 / 1793600603");
  // f) the pointer cannot be read before the commit: the inactive slot is unknown, nothing is written
  const std::string g3rb = std::string(G3) + "/1793600603";
  const std::string slotABefore = slotBytes("config_a"), slotBBefore = slotBytes("config_b");
  Preferences::hostReadFault("active_slot", 1000, "");  // every read of the pointer in this delivery
  parsed = deliver(config(q(G1), 1793600604u, "nopointer"), ack);
  Preferences::hostReadFault("", 0);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_failed" &&
            !ConfigHandler::restartPending() && !SUPERSEDED() && hello() == g3rb &&
            slotBytes("config_a") == slotABefore && slotBytes("config_b") == slotBBefore,
        "F2.3-7", "active_slot unreadable before the commit: nothing written (both slots unchanged), rejected "
                  "nvs_write_failed, nothing superseded (ACK " + str(ack, "status") + "/" + str(ack, "reason") + ")");
  // g) the pointer cannot be read after the switch: neither definite result has its evidence
  Preferences::hostReadFault("active_slot", 2, "active_slot");
  parsed = deliver(config(q(G1), 1793600605u, "pointerread"), ack);
  Preferences::hostReadFault("", 0);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "nvs_write_uncertain" &&
            ConfigHandler::restartPending() && SUPERSEDED() && !xAppReady(),
        "F2.3-8", "active_slot unreadable after the switch: uncertain, superseded, restart pending");
  boot();
  check(hello() == std::string(G1) + "/1793600605", "F2.3-8r", "after the restart: G1 / 1793600605");

  // d) control: an unfaulted commit is applied
  parsed = deliver(config(q(G3), 1793600606u, "clean"), ack);
  check(parsed && str(ack, "status") == "applied" && ack["restart"].as<bool>() && SUPERSEDED(), "F2.3-4",
        "control: an unfaulted commit is ACKed applied restart=true");
  boot();
  check(hello() == std::string(G3) + "/1793600606", "F2.3-4r", "after the restart: G3 / 1793600606");

  // ── 8. R4c F2.4: calibration in the restart flush window ──
  std::string analog = config(q(G2), 1793600700u, "analog");
  analog.replace(analog.find("ds18b20"), 7, "analog_ph");
  analog.replace(analog.find("\"pin\":4"), 7, "\"pin\":34");
  parsed = deliver(analog, ack);
  boot();
  check(parsed && str(ack, "status") == "applied" && hello() == std::string(G2) + "/1793600700" && xAppReady() &&
            coefficients() == "none",
        "F2.4-0", "an analog_ph configuration (G2) applied; no coefficients yet");
  // Control: ordinary calibration outside the transition.
  parsed = deliver(calCommand("calibrate", "cal1"), ack);
  const bool started = parsed && str(ack, "status") == "started";
  parsed = deliver(calCommand("calibrate_save", "save1", ",\"slope\":1.5,\"offset\":0.5"), ack);
  check(started && parsed && str(ack, "status") == "applied" && coefficients() == "1.5/0.5", "F2.4-1",
        "control: calibrate, then calibrate_save outside a transition: applied, coefficients 1.5/0.5");
  boot();
  check(coefficients() == "1.5/0.5", "F2.4-1r", "control: the coefficients survive a reboot");
  // The reported case: calibration started under G2, a successor committed, then the save.
  parsed = deliver(calCommand("calibrate", "cal2"), ack);
  const bool started2 = parsed && str(ack, "status") == "started";
  std::string successor = analog;
  successor.replace(successor.find(G2), std::strlen(G2), G3);
  successor.replace(successor.find("1793600700"), 10, "1793600701");
  parsed = deliver(successor, ack);
  check(started2 && parsed && str(ack, "status") == "applied" && ConfigHandler::restartPending() && SUPERSEDED(),
        "F2.4-2", "calibration started, then the successor (G3) committed: restart pending, superseded");
  parsed = deliver(calCommand("calibrate_save", "save2", ",\"slope\":3,\"offset\":2,\"node_generation\":\"" +
                                                       std::string(G2) + "\""), ack);
  const std::string saveStatus = str(ack, "status") + "/" + str(ack, "reason");
  const bool saveRefused = parsed && saveStatus == "rejected/restart_pending" && coefficients() == "1.5/0.5";
  bool othersRefused = true;
  for (const char* c : {"calibrate", "calibrate_abort"}) {
    const bool p2 = deliver(calCommand(c, std::string("x") + c), ack);
    othersRefused = othersRefused && p2 && str(ack, "reason") == "restart_pending";
  }
  check(saveRefused && othersRefused, "F2.4-3",
        "flush window: calibrate_save refused restart_pending, nothing persisted (calibrate / calibrate_abort "
        "refused too; save ACK " + saveStatus + ")");
  boot();
  check(hello() == std::string(G3) + "/1793600701" && coefficients() == "1.5/0.5", "F2.4-4",
        "after the restart: G3, and the stale coefficients (3.0/2.0) were never persisted (" + coefficients() + ")");
  parsed = deliver(calCommand("calibrate", "cal3"), ack);
  check(parsed && str(ack, "status") == "started", "F2.4-5", "under G3 calibration works again");
  deliver(calCommand("calibrate_abort", "abort3"), ack);

  // ── 9. R4c F5: explicit null and ACK serialization ──
  const uint32_t curVer = ConfigStore::currentVersion();
  std::string nul = config("null", 1793600800u, "q\\\"id");  // command_id q"id
  parsed = deliver(nul, ack);
  check(parsed && str(ack, "status") == "rejected" && str(ack, "reason") == "invalid_node_generation" &&
            str(ack, "command_id") == "q\"id" && ack["node_generation"].isNull() &&
            ConfigStore::currentVersion() == curVer && !ConfigHandler::restartPending() && !SUPERSEDED(),
        "F5-6", "explicit null node_generation: rejected invalid_node_generation before the commit (nothing "
                "committed, no restart); the ACK is JSON and correlates by the escaped command_id");
  parsed = deliver(config("\"gen_7c2e\\\"bad\"", 1793600801u, "quote"), ack);
  check(parsed && str(ack, "reason") == "invalid_node_generation" && str(ack, "command_id") == "quote" &&
            ack["node_generation"].isNull() && ConfigStore::currentVersion() == curVer,
        "F5-7", "a generation containing a quote: rejected, the ACK is valid JSON and omits the malformed value");
  parsed = deliver(calCommand("calibrate", "calq", ",\"node_generation\":\"x\\\"y\""), ack);
  check(parsed && str(ack, "command_id") == "calq" && ack["node_generation"].isNull(), "F5-8",
        "a calibration ACK for a malformed generation is valid JSON without it");
  deliver(calCommand("calibrate_abort", "abortq"), ack);
  check(camera("null") == "invalid_command", "F5-9", "a camera command with an explicit null generation: refused");
  std::string absent = config(q(G3), 1793600803u, "absent");
  absent.replace(absent.find("\"node_generation\":"), std::strlen("\"node_generation\":") + 38 + 1, "");
  parsed = deliver(absent, ack);
  check(parsed && str(ack, "status") == "applied" && ack["node_generation"].isNull(), "F5-10",
        "an ABSENT member stays the compatible case: committed and ACKed applied (the identity then fails "
        "closed after the restart, R4 F5)");
  boot();
  check(hello() == "withheld" && !xAppReady(), "F5-10r",
        "after the restart: a configuration without node_generation has no identity (no hello, not ready)");

  // ── 10. R4c F3: a configured device without a runtime entry ──
  std::string historical = config(q(G3), 1793600900u, "historical");
  historical.replace(historical.find("\"type\":\"ds18b20\",\"pin\":4"), std::strlen("\"type\":\"ds18b20\",\"pin\":4"),
                     "\"type\":\"generic_i2c\",\"pin\":null");
  parsed = deliver(historical, ack);
  check(parsed && str(ack, "status") == "applied", "F3-1",
        "the production validator accepts a historical generic_i2c device (committed, ACKed applied)");
  boot();
  check(xSchedulerEntries() == 0 && !xAppReady() && hello() == std::string(G3) + "/1793600900", "F3-2",
        "after the restart: no runtime entry for it, appReady() false (identity known, hello sent)");
  parsed = deliver(config(q(G3), 1793600901u, "supported"), ack);
  boot();
  check(xSchedulerEntries() == 1 && xAppReady(), "F3-3", "control: the supported ds18b20 configuration is ready");

  std::printf("config-transition: %d checks, %d failed\n", g_checks, g_failures);
  return g_failures == 0 ? 0 : 1;
}
