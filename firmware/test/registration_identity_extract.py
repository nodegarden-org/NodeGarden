#!/usr/bin/env python3
"""The registration identity of a provisioned node (issue #48, R2).

main.cpp, config_handler.cpp and camera_runtime.cpp are not host translation
units, so this test extracts the PRODUCTION code, verbatim, from the firmware
tree under test:

    main.cpp            helloEvidence(), appReady(), publishRuntimeStatus(),
                        onMqttConnected(), applyStoredConfig() (R4 trees)
                        and loop()'s stored-config build
    config_handler.cpp  handleMessage()'s node_generation read and its
                        camera_capture branch
    camera_runtime.cpp  applyConfig(), requestManualCapture() and the camera
                        event publication
    scheduler.cpp       Scheduler::begin() / built(), the driver selection
                        (makeDriver) and the calibration entry points, with
                        their state (the measurement envelope's
                        node_generation; R4c F3: a configured device without
                        a driver is not applied)

and compiles them with the REAL camera config parsing, CameraService (over
test/camera_fake_driver.h), manual capture journal, camera event builder,
ProvisionedStatus, ConfigIdentity (when the tree has it) and the V1 hello
encoder and codec. Only I/O is stubbed: the broker, ConfigStore's NVS (the
stored document and version), Wi-Fi, the clock, the OTA platform evidence
and the sensor driver classes (DRIVER_STANDINS: each header's constructor
and typeName(), no hardware). The shim's String is std::string, so the
extracted text's `.isEmpty()` reads `.empty()`.

test/registration_identity_driver.cpp runs the scenarios and prints one OBS
line per observation; the expected tables are below.

    test/registration_identity_extract.py <work dir> <ArduinoJson src dir>
        [--tree <firmware dir>] [--expect corrected|defective]

--expect defective runs the 8f2bdf1 baseline tree and requires the issue
#48 failure signature (a camera:null or camera-less configuration sends no
encodable hello, no runtime_status and refuses current-generation camera
commands); --expect corrected (the default) requires the corrected tables.

Exit status: 0 the tree behaves as expected, 1 it does not, 2 build error.
"""

import argparse
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
FW = HERE.parent

G1 = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718"
G2 = "gen_1f00d5e6a7b8c9d0e1f2a3b4c5d6e7f8"


def block(text: str, start: str) -> str:
    pos = text.index(start)
    depth, i = 0, text.index("{", pos)
    while True:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[pos:i + 1]
        i += 1


PRELUDE = r'''
#include <Arduino.h>
#include <ArduinoJson.h>
#include <cstring>
#include <memory>
#include <string>
#include <vector>
#include "config.h"
#include "core/logging.h"
#include "camera/camera_config.h"
#include "camera/camera_event.h"
#include "camera/camera_runtime.h"
#include "camera/camera_service.h"
#include "camera/manual_capture_journal.h"
#include "core/camera_board_profile.h"
#include "ota/ota_evidence.h"
#include "ota/ota_hello.h"
#include "runtime/provisioned_status.h"
#include "runtime/time_sync.h"
#include "camera_fake_driver.h"
@IDENTITY_INCLUDE@

struct XPub { std::string topic, payload; };
static std::vector<XPub> g_pubs;
static bool g_subscribe = true, g_enqueue = true;
static int g_subscriptions = 0, g_attempts = 0;
std::vector<XPub>& xPubs() { return g_pubs; }

// ── I/O stand-ins ───────────────────────────────────────────────────────
namespace NgMqtt {
bool connected() { return true; }
bool publish(const String& t, const String& p) { g_pubs.push_back({t, p}); return true; }
bool publishRetained(const String& t, const String& p) {
  ++g_attempts;
  if (!g_enqueue) return false;
  g_pubs.push_back({t, p});
  return true;
}
bool subscribe(const String&, int) { ++g_subscriptions; return g_subscribe; }
}  // namespace NgMqtt
namespace NodeIdentity { const String& nodeId() { static const String id = "3c71bf"; return id; } }
namespace WifiManager { String ip() { return "192.168.8.42"; } }
namespace HardwareInfo {
String topic() { return "nodegarden/unprovisioned/3c71bf/hardware_info"; }
String buildJson() { return "{}"; }
}  // namespace HardwareInfo
namespace TimeSync {
bool synced() { return false; }
uint32_t nowEpoch() { return 0; }
uint32_t secondsSinceBoot() { return 7; }
}  // namespace TimeSync
namespace OtaEvidence {
const char* resetReasonToken() { return "poweron"; }
uint32_t uptimeS() { return 22; }
OtaJournal::RunningEvidence running() {
  OtaJournal::RunningEvidence r;
  std::memset(&r, 0, sizeof r);
  r.slot = OtaJournal::kRunningOta0;
  r.img_state = OtaCodes::kOtaValid;
  return r;
}
}  // namespace OtaEvidence
static bool g_provisioned = false;
namespace ConfigHandler { bool isProvisioned() { return g_provisioned; } }
static bool g_hasStored = false;
static String g_storedJson;
static uint32_t g_storedVersion = 0;
namespace ConfigStore {
bool load(String& j, uint32_t& v) {
  if (!g_hasStored) return false;
  j = g_storedJson;
  v = g_storedVersion;
  return true;
}
}  // namespace ConfigStore

// ── scheduler.cpp (state, the driver selection, begin, built, calibration) ──
@SCHEDULER_DECL@
'''

TAIL = r'''
// ── harness entry points ────────────────────────────────────────────────
static String s_nodeId = "3c71bf";
static String s_manualCommandThisBoot;
static int g_ackStatus = -1;
static void ackCameraCapture(const String&, const String&, const String&,
                             const Camera::ManualCaptureResult& result) {
  g_ackStatus = static_cast<int>(result.status);
}
// The command as it arrives: a JSON member (any bytes, NUL included, are
// escaped by the serializer) parsed back, then handleMessage()'s own read of
// node_generation and its camera_capture branch.
static void cameraCommand(const std::string& generation, const String& commandId) {
  JsonDocument doc;
  {
    JsonDocument wire;
    wire["cmd"] = "camera_capture";
    if (generation != "<absent>") wire["node_generation"] = generation;
    std::string payload;
    serializeJson(wire, payload);
    deserializeJson(doc, payload);
  }
  const bool fromProvisioned = true;
  const String cmd = "camera_capture";
  const String statusTopic = "nodegarden/3c71bf/status";
  @GENERATION_READ@
  @CAMERA_BRANCH@
}
int xCameraCommand(const std::string& generation, const std::string& commandId) {
  g_ackStatus = -1;
  cameraCommand(generation, commandId);
  return g_ackStatus;
}
void xReboot(bool cameraBoard) {
  @LOADED_RESET@
  s_forceRuntimeStatus = true;
  s_lastRuntimeStatus = "";
  s_manualCommandThisBoot = "";
  s_nodeGeneration = "";
  s_built = false;
  s_calibratingId = "";
  @IDENTITY_RESET@
  s_service.clearConfig();
  s_driver = FakeCameraDriver();
  const char* id = cameraBoard ? "bp_esp32cam" : "bp_devkit30";
  for (unsigned i = 0; i < CameraBoard::PROFILE_COUNT; ++i)
    if (std::strcmp(CameraBoard::PROFILES[i].boardProfileId, id) == 0)
      s_service.begin(CameraBoard::PROFILES[i], &s_driver, 0x1234, millis());
  s_begun = true;
  g_provisioned = false;
  g_pubs.clear();
}
void xProvision(bool p) { g_provisioned = p; }
void xStore(const std::string& json, uint32_t v) {
  g_hasStored = true;
  g_storedJson = json;
  g_storedVersion = v;
}
void xLoop() { @LOAD_BLOCK@ }
bool xHello(OtaHello::Evidence* e) { return helloEvidence(e); }
bool xAppReady() { return appReady(); }
void xConnected() { onMqttConnected(); }
void xRuntimeStatus() { publishRuntimeStatus(); }
std::string xSchedulerGeneration() { return s_nodeGeneration; }
void xAdvance(unsigned long ms) { g_hostMillis += ms; }
'''

# Exercise the real connect handler and refresh across millis() wraparound.
# Older historical trees have only the connect handler.
DISCOVERY_CHECK = r'''
bool xCheckDiscovery() {
  g_hostMillis = 0xffffff00u;
  g_subscribe = false;
  onMqttConnected();
  if (g_subscriptions != 1 || g_attempts) return false;
  g_subscribe = true;
  g_enqueue = false;
  g_hostMillis += 4999;
  serviceDiscovery(false);
  if (g_subscriptions != 1 || g_attempts) return false;
  ++g_hostMillis;
  serviceDiscovery(false);
  if (g_subscriptions != 2 || g_attempts != 1 || !g_pubs.empty()) return false;
  g_enqueue = true;
  g_hostMillis += 5000;
  serviceDiscovery(false);
  if (g_pubs.size() != 1 || g_pubs[0].payload.empty() ||
      g_pubs[0].topic != HardwareInfo::topic()) return false;
  g_hostMillis += 59999;
  serviceDiscovery(false);
  if (g_pubs.size() != 1) return false;
  ++g_hostMillis;
  serviceDiscovery(false);
  if (g_pubs.size() != 2 || g_subscriptions != 2) return false;
  onMqttConnected();
  if (g_pubs.size() != 3 || g_subscriptions != 3) return false;
  g_provisioned = true;
  g_hostMillis += 60000;
  serviceDiscovery(false);
  g_provisioned = false;
  g_hostMillis = 0;
  return g_pubs.size() == 3 && g_attempts == 4;
}
'''

BASELINE_STATE = '''
static bool     s_cfgKnown = false;
static uint32_t s_cfgVersion = 0;
static String   s_cfgGeneration;
'''

# The tree's own configuration / camera sources (ConfigIdentity added when
# the tree has it), and the hello encoder and codec (unchanged by issue #48;
# test/baseline_e2e.py links the node's own copies instead).
CONFIG_SOURCES = [
    "src/camera/camera_types.cpp", "src/camera/capture_id.cpp", "src/camera/capture_cache.cpp",
    "src/camera/camera_service.cpp", "src/camera/camera_config.cpp", "src/camera/camera_capability.cpp",
    "src/camera/manual_capture_journal.cpp", "src/camera/camera_event.cpp",
    "src/camera/camera_http_contract.cpp", "src/runtime/provisioned_status.cpp",
]
HELLO_SOURCES = [
    "src/ota/ota_hello.cpp", "src/ota/journal_state.cpp", "src/ota/journal_write.cpp",
    "src/ota/journal_select.cpp", "src/ota/journal_record.cpp", "src/ota/ota_session.cpp",
    "src/ota/protocol_v1.cpp", "src/ota/canonical_json.cpp", "src/ota/sha256.cpp",
]

# The stand-ins replace these I/O namespaces; the extracted text is renamed
# with them, so the unit also links next to their real implementations
# (the E2E node's mqtt_client.cpp, wifi_manager.cpp, ...).
STANDIN_NAMESPACES = {
    "NgMqtt": "XMqtt", "NodeIdentity": "XNodeIdentity", "WifiManager": "XWifi",
    "HardwareInfo": "XHardwareInfo", "TimeSync": "XTimeSync", "OtaEvidence": "XOtaEvidence",
    "ConfigHandler": "XConfigHandler", "ConfigStore": "XConfigStore",
}


def config_sources(tree: pathlib.Path) -> list[str]:
    sources = [str(tree / s) for s in CONFIG_SOURCES]
    if (tree / "src/config/config_identity.cpp").exists():
        sources.append(str(tree / "src/config/config_identity.cpp"))
    return sources


# R4c F3: scheduler.cpp's PRODUCTION driver selection (makeDriver, verbatim)
# over stand-in driver classes. Each has its header's constructor and
# reports the typeName() its header defines; none touches hardware, and the
# scheduler does not judge begin() (a sensor that does not answer is a
# missing reading, not an unbuilt runtime entry). A configured device whose
# type has no driver (makeDriver returns nullptr) stays exactly as in
# production.
DRIVER_STANDINS = r'''
#ifndef INPUT
#define INPUT 0x01
#define INPUT_PULLUP 0x05
#define INPUT_PULLDOWN 0x09
#endif
struct Driver {
  explicit Driver(std::string type) : type_(std::move(type)) {}
  virtual ~Driver() = default;
  bool begin() { return true; }
  const char* typeName() const { return type_.c_str(); }
  std::string type_;
};
struct Bme280Driver : Driver { explicit Bme280Driver(const String&) : Driver("bme280") {} };
struct Bmp280Driver : Driver { explicit Bmp280Driver(const String&) : Driver("bmp280") {} };
struct Bh1750Driver : Driver { explicit Bh1750Driver(const String&) : Driver("bh1750") {} };
struct Ds18b20Driver : Driver { Ds18b20Driver(const String&, uint8_t) : Driver("ds18b20") {} };
struct GenericDigitalDriver : Driver {
  GenericDigitalDriver(const String&, uint8_t, const String& type, uint8_t, bool) : Driver(type) {}
};
struct AnalogDriver : Driver {
  AnalogDriver(const String&, uint8_t, const String& kind) : Driver(kind == "ph" ? "analog_ph" : "analog_ec") {}
};
struct GenericAnalogDriver : Driver {
  GenericAnalogDriver(const String&, uint8_t, const String& type, float, float, float, float, const String&)
      : Driver(type) {}
  GenericAnalogDriver(const String&, uint8_t, const String& type) : Driver(type) {}
};
'''


def scheduler_unit(s: str, r4: bool) -> str:
    """scheduler.cpp's state, makeDriver, begin(), built() and the calibration
    entry points, verbatim, over DRIVER_STANDINS."""
    code = DRIVER_STANDINS
    # The anonymous namespace's state and makeDriver(), as they follow each other.
    body = s[s.index("struct Entry {"):s.index("}  // namespace", s.index("String             s_calibratingId"))]
    if "std::unique_ptr<Driver> makeDriver(" not in body:
        raise ValueError("scheduler.cpp: makeDriver() not found after the scheduler state")
    code += body
    code += block(s, "bool Scheduler::begin(" if r4 else "void Scheduler::begin(") + "\n"
    code += block(s, "bool Scheduler::built()") + "\n"
    for fn in ("bool Scheduler::isCalibratable(", "String Scheduler::calibratingDevice()",
               "void Scheduler::startCalibration(", "void Scheduler::stopCalibration()"):
        code += block(s, fn) + "\n"
    return code + "size_t xSchedulerEntries() { return s_entries.size(); }\n"


SCHEDULER_DECL = ("namespace Scheduler { %s bool built(); bool isCalibratable(const String&); "
                  "String calibratingDevice(); void startCalibration(const String&); void stopCalibration(); }")


def _rename(code: str) -> str:
    import re
    for real, standin in STANDIN_NAMESPACES.items():
        code = re.sub(r"\b%s(?=::|\s*\{)" % real, standin, code)
        code = code.replace("namespace %s " % real, "namespace %s " % standin)
    return code


def generation_read(handler: str) -> str:
    """handleMessage()'s own statements that read node_generation, verbatim."""
    start = handler.index("    const String commandId = ")
    start = handler.index("\n", start) + 1
    return handler[start:handler.index("    if (commandId.isEmpty())", start)]


def extract(tree: pathlib.Path) -> str:
    m = (tree / "src/main.cpp").read_text()
    h = (tree / "src/config/config_handler.cpp").read_text()
    r = (tree / "src/camera/camera_runtime.cpp").read_text()
    s = (tree / "src/runtime/scheduler.cpp").read_text()
    corrected = (tree / "src/config/config_identity.h").exists()
    # R4 F3 trees apply the stored config through one parse (applyStoredConfig).
    r4 = "static bool applyStoredConfig(" in m
    code = PRELUDE.replace("@IDENTITY_INCLUDE@",
                           '#include "config/config_identity.h"' if corrected else "")
    code = code.replace("@SCHEDULER_DECL@", SCHEDULER_DECL % (
        "bool begin(JsonDocument&);" if r4 else "void begin(const String&);"))
    code += scheduler_unit(s, r4)
    # camera_runtime.cpp: its state, the event publication, the two entry points.
    code += ("namespace {\nCamera::CameraService s_service;\nFakeCameraDriver s_driver;\nbool s_begun = false;\n"
             + block(r, "void publish(const String& nodeId, const Camera::CaptureEvent& event)") + "\n}\n")
    code += block(r, "Camera::ManualCaptureResult CameraRuntime::requestManualCapture(") + "\n"
    code += block(r, "bool CameraRuntime::applyConfig(JsonDocument& doc)" if r4
                  else "void CameraRuntime::applyConfig(const String& configJson)") + "\n"
    code += "const Camera::CameraService& CameraRuntime::service() { return s_service; }\n"
    # main.cpp: its state, then the functions under test.
    code += ("static bool s_configLoaded = false;\nstatic bool s_configApplied = false;\n" if r4
             else "static bool s_schedulerBuilt = false;\n")
    code += "static bool s_forceRuntimeStatus = true;\nstatic String s_lastRuntimeStatus;\n"
    if not corrected:
        code += BASELINE_STATE
    if r4:
        code += block(m, "static bool applyStoredConfig(") + "\n"
    code += block(m, "static bool appReady()") + "\n"
    code += block(m, "static bool helloEvidence(OtaHello::Evidence* e)") + "\n"
    code += block(m, "static void publishRuntimeStatus()") + "\n"
    discovery = "static void serviceDiscovery(" in m
    if discovery:
        code += block(m, "static void serviceDiscovery(") + "\n"
    code += block(m, "static void onMqttConnected()") + "\n"
    tail = TAIL.replace("@CAMERA_BRANCH@", block(h, 'if (cmd == "camera_capture")'))
    tail = tail.replace("@GENERATION_READ@", generation_read(h))
    tail = tail.replace("@LOAD_BLOCK@", block(m, "if (ConfigHandler::isProvisioned() && !s_configLoaded)" if r4
                                              else "if (ConfigHandler::isProvisioned() && !s_schedulerBuilt)"))
    tail = tail.replace("@LOADED_RESET@", "s_configLoaded = false; s_configApplied = false;" if r4
                        else "s_schedulerBuilt = false;")
    has_clear = corrected and "void clear();" in (tree / "src/config/config_identity.h").read_text()
    tail = tail.replace("@IDENTITY_RESET@", "ConfigIdentity::clear();" if has_clear
                        else "ConfigIdentity::adopt(ConfigIdentity::Identity());" if corrected
                        else 's_cfgKnown = false; s_cfgVersion = 0; s_cfgGeneration = "";')
    code += tail
    return _rename(code.replace(".isEmpty()", ".empty()"))


# ── expected tables ──────────────────────────────────────────────────────
# (scenario, step) -> fields. hello: "<gen>/<version>", "unprovisioned",
# "withheld" (no hello: helloEvidence false) or "encode_fail" (the V1 encoder
# refused the evidence). sched: the measurement envelope's node_generation.

def _ok(gen, version, cur, event, sched=None):
    return {"hello": f"{gen}/{version}", "health": gen, "rt": gen, "ready": "1",
            "sched": sched or gen, "cam_stale": "invalid_command", "cam_cur": cur, "event": event}


def _none(sched, cur="invalid_command"):
    return {"hello": "withheld", "health": "withheld", "rt": "withheld", "ready": "0",
            "sched": sched, "cam_stale": "invalid_command", "cam_cur": cur, "event": "none"}


NOT_READY = ("camera_not_ready", "none")


def corrected_table():
    t = {("camnull", "unprovisioned"): {"hello": "unprovisioned", "health": "withheld", "rt": "withheld",
                                         "ready": "0", "sched": "-", "cam_stale": "invalid_command",
                                         "cam_cur": "invalid_command", "event": "none"}}
    for step in ("provisioned_in_place", "reconnect", "cold_boot"):
        t[("camnull", step)] = _ok(G1, 1793600000, *NOT_READY)
    t[("camomit", "cold_boot_devkit")] = _ok(G1, 1793600001, *NOT_READY)
    t[("camomit", "cold_boot_cam_board")] = _ok(G1, 1793600001, *NOT_READY)
    t[("camconf", "cold_boot")] = _ok(G1, 1793600002, "captured", G1)
    t[("camconf", "reconnect")] = _ok(G1, 1793600002, "captured", G1)
    t[("camnosched", "cold_boot")] = _ok(G1, 1793600003, "captured", G1)
    t[("camconf_devkit", "cold_boot")] = _ok(G1, 1793600004, *NOT_READY)
    t[("readd", "with_camera")] = _ok(G1, 1793600010, "captured", G1)
    t[("readd", "camera_removed")] = _ok(G1, 1793600011, *NOT_READY)
    t[("readd", "camera_readded")] = _ok(G1, 1793600012, "captured", G1)
    t[("genreplace", "camnull")] = _ok(G2, 1793600020, *NOT_READY)
    t[("genreplace", "camconf")] = _ok(G2, 1793600021, "captured", G2)
    # No identity: nothing identity-bound. The scheduler keeps carrying the
    # document's raw value (unchanged; the Hub's accepts_generation refuses
    # anything but the registration's own).
    raw = {"missing": "-", "short": "g1", "upper_prefix": "GEN_7C2E9A41D05B38F6E1A2C3D4B5F60718",
           "upper_hex": "gen_7C2E9A41D05B38F6E1A2C3D4B5F60718", "all_zero": "gen_" + "0" * 32,
           "too_long": G1 + "0", "empty": "-", "number": "-", "null": "-"}
    for step, sched in raw.items():
        t[("badgen", step)] = _none(sched)
    t[("badgen", "version_mismatch")] = _none(G1)
    # R4 F5: a stored value that is a well-formed generation followed by an
    # embedded NUL and more bytes is no identity (the scheduler carries no
    # truncation of it either); against a well-formed stored G1, a command
    # whose value is G1 + NUL + more is stale, as is a missing one.
    t[("badgen", "nul_suffix")] = _none("-")
    t[("f5", "nul_command")] = _ok(G1, 1793600060, "captured", G1)
    t[("f5", "absent_command")] = _ok(G1, 1793600060, "captured", G1)
    return t


def defective_signature():
    """What issue #48 says the baseline does, and what must still work there."""
    sig = {}
    for key in (("camnull", "provisioned_in_place"), ("camnull", "reconnect"), ("camnull", "cold_boot"),
                ("camomit", "cold_boot_devkit"), ("camomit", "cold_boot_cam_board"),
                ("readd", "camera_removed"), ("genreplace", "camnull")):
        # ready=1: the post-boot readiness accepted the empty generation.
        sig[key] = {"hello": "encode_fail", "health": "withheld", "rt": "withheld", "ready": "1",
                    "cam_cur": "invalid_command", "event": "none"}
    for key, gen, version in ((("camconf", "cold_boot"), G1, 1793600002),
                              (("readd", "with_camera"), G1, 1793600010),
                              (("genreplace", "camconf"), G2, 1793600021)):
        sig[key] = _ok(gen, version, "captured", gen)
    return sig


def parse(out: str) -> dict:
    seen = {}
    for line in out.splitlines():
        if not line.startswith("OBS "):
            continue
        parts = line.split()
        seen[(parts[1], parts[2])] = dict(p.split("=", 1) for p in parts[3:])
    return seen


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("ajson")
    ap.add_argument("--tree", default=str(FW))
    ap.add_argument("--expect", choices=("corrected", "defective"), default="corrected")
    a = ap.parse_args()
    work, tree = pathlib.Path(a.work), pathlib.Path(a.tree).resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        code = extract(tree)
        if "static void serviceDiscovery(" in code:
            code += _rename(DISCOVERY_CHECK)
        elif tree != FW:
            code += "bool xCheckDiscovery() { return true; }\n"  # historical trees
        else:
            raise ValueError("no discovery refresh in the current firmware")
    except ValueError as e:
        print(f"extraction failed: {e}")
        return 2
    (work / "registration_identity_extracted.cpp").write_text(code)
    sources = config_sources(tree) + [str(tree / s) for s in HELLO_SOURCES]
    exe = work / "registration_identity"
    cc = ["g++", "-std=c++17", *os.environ.get("NG_HOST_CXXFLAGS", "").split(), "-Wall", "-Wno-unused-function", "-I", str(FW / "test/shim"), "-I", str(FW / "test"),
          "-I", str(tree / "include"), "-I", str(tree / "src"), "-isystem", a.ajson,
          str(FW / "test/registration_identity_driver.cpp"), str(work / "registration_identity_extracted.cpp"),
          *sources, "-o", str(exe)]
    b = subprocess.run(cc, capture_output=True, text=True)
    if b.returncode != 0:
        print(b.stderr[-4000:])
        return 2
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode != 0 or "END" not in r.stdout:
        print(f"driver failed (exit {r.returncode})")
        return 1
    seen = parse(r.stdout)
    want = corrected_table() if a.expect == "corrected" else defective_signature()
    failures = 0
    for key, fields in want.items():
        got = seen.get(key)
        if got is None:
            print(f"FAIL {key}: not observed")
            failures += 1
            continue
        for f, v in fields.items():
            if got.get(f) != str(v):
                print(f"FAIL {key[0]}/{key[1]} {f}: got {got.get(f)} want {v}")
                failures += 1
    if a.expect == "corrected" and set(seen) != set(want):
        print(f"FAIL unexpected observations: {sorted(set(seen) ^ set(want))}")
        failures += 1
    checks = sum(len(v) for v in want.values())
    print(f"registration-identity ({a.expect}, {tree}): {len(seen)} observations, {checks} checks, "
          f"{failures} failed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
