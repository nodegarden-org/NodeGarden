#!/usr/bin/env python3
"""Post-boot trial health, the application side (re-acceptance finding 1;
issue #48 R4 F3).

main.cpp is not a host translation unit, so this test extracts the
PRODUCTION code that decides local readiness, verbatim: main.cpp's
applyStoredConfig() (R4 trees), appReady() and loop()'s stored-config load
block, runtime/scheduler.cpp's Scheduler::begin() / built() with their state,
and camera_runtime.cpp's CameraRuntime::applyConfig(). They are compiled
with ArduinoJson behind an allocator that can fail, the REAL camera config
parsing and CameraService (fake camera driver) and the REAL ConfigIdentity;
the stored configuration is a stand-in for ConfigStore's NVS. That unit is
linked with the REAL OTA Core and ESP trial controls over the IDF shim
(test/test_ota_post_boot.cpp's harness), whose T09 decision reads
appReady(): with an active Hub grant a candidate is confirmed only when the
configuration was applied completely, and rolled back at the deadline
otherwise.

Faults (R4 F3): the reported one, every allocation of the camera step
failing (Codex's camera parse allocation failure); a sweep over every
allocation of the whole load (a configuration that is ready must be the
whole configuration: scheduler built, camera block as configured, identity
known); a camera member that is not an object. Normal: camera:null,
omitted, configured camera and a camera without a schedule, each with a
supported sensor device. R4c F3: scheduler.cpp's production driver
selection (makeDriver, over stand-in driver classes): a configured device
without a driver (the historical generic_i2c) is not ready and never
confirms; several supported devices and a camera-only configuration are.

    test/app_ready_extract.py <work dir> <ArduinoJson src dir> [--tree <fw>] <source>...

Exit status: 0 all checks passed, 1 a check failed, 2 extraction/build error.
"""

import argparse
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
FW = HERE.parent
sys.path.insert(0, str(HERE))
import registration_identity_extract as R  # noqa: E402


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
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <string>
#include <vector>
#include "camera/camera_config.h"
#include "camera/camera_service.h"
#include "core/camera_board_profile.h"
#include "config/config_identity.h"
#include "camera_fake_driver.h"
// Fault injection: while armed, allocations fail from the g_failAt-th on
// (-1: none fail; the count still runs).
static bool g_armed = false, g_armAll = false, g_armCamera = false;
static long g_failAt = -1, g_allocs = 0;
static bool failNow() {
  if (!g_armed) return false;
  const long n = g_allocs++;
  return g_failAt >= 0 && n >= g_failAt;
}
// Only allocations and GROWING reallocations fail: a shrinking realloc
// does not fail on the device heap (multi_heap shrinks in place), and
// ArduinoJson 7.4.3's StringBuilder::save() does not check that result.
static std::map<void*, size_t> g_sizes;
struct FaultAllocator : ArduinoJson::Allocator {
  void* allocate(size_t n) override {
    if (failNow()) return nullptr;
    void* p = std::malloc(n);
    g_sizes[p] = n;
    return p;
  }
  void deallocate(void* p) override { g_sizes.erase(p); std::free(p); }
  void* reallocate(void* p, size_t n) override {
    if (n > g_sizes[p] && failNow()) return nullptr;
    void* q = std::realloc(p, n);
    if (q != nullptr) { g_sizes.erase(p); g_sizes[q] = n; }
    return q;
  }
} g_mem;
struct ExtractDoc : ArduinoJson::JsonDocument {
  ExtractDoc() : ArduinoJson::JsonDocument(&g_mem) {}
};
#define JsonDocument ExtractDoc
#define LOG_E(...) (void)0
#define LOG_W(...) (void)0
#define LOG_I(...) (void)0
'''

STUBS = r'''
static std::string g_stored;
static uint32_t g_storedVersion = 0;
namespace ConfigHandler { bool isProvisioned() { return true; } }
namespace ConfigStore {
bool load(String& j, uint32_t& v) { j = g_stored; v = g_storedVersion; return true; }
}  // namespace ConfigStore
namespace {
Camera::CameraService s_service;
FakeCameraDriver s_driver;
bool s_begun = false;
}  // namespace
'''

API = r'''
bool extractedReady() { return appReady(); }
bool extractedBuilt() { return Scheduler::built(); }
bool extractedCameraPresent() { return s_service.config().present; }
bool extractedIdentityKnown() { return ConfigIdentity::effective().known; }
long extractedAllocs() { return g_allocs; }
// A boot: the camera runtime begun on a camera board, nothing loaded yet.
// mode 0: no fault; 1: faults over the whole load; 2: the camera step only.
void extractedBoot(const std::string& json, uint32_t version, int mode, long failAt) {
  g_stored = json;
  g_storedVersion = version;
  @LOADED_RESET@
  ConfigIdentity::@IDENTITY_RESET@;
  s_service.clearConfig();
  s_driver = FakeCameraDriver();
  for (unsigned i = 0; i < CameraBoard::PROFILE_COUNT; ++i)
    if (std::strcmp(CameraBoard::PROFILES[i].boardProfileId, "bp_esp32cam") == 0)
      s_service.begin(CameraBoard::PROFILES[i], &s_driver, 0x1234, millis());
  s_begun = true;
  g_armAll = mode == 1;
  g_armCamera = mode == 2;
  g_failAt = failAt;
  g_allocs = 0;
}
void extractedLoad() {
  g_armed = g_armAll;
  @LOAD_BLOCK@
  g_armed = false;
}
'''

DRIVER = r'''
#define main fixture_main
#include "test_ota_post_boot.cpp"
#undef main
#include <string>
bool extractedReady();
bool extractedBuilt();
bool extractedCameraPresent();
bool extractedIdentityKnown();
long extractedAllocs();
void extractedBoot(const std::string& json, uint32_t version, int mode, long failAt);
void extractedLoad();
size_t xSchedulerEntries();

static const char* kGen = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
static std::string stored(const char* camera) {
  std::string d = std::string("{\"config_version\":1,\"node_generation\":\"") + kGen +
                  "\",\"power_policy\":\"wired\",\"devices\":{\"soil\":{\"type\":\"ds18b20\",\"pin\":4}},"
                  "\"intervals\":{\"soil\":60}";
  if (camera != nullptr) d += std::string(",\"camera\":") + camera;
  return d + "}";
}
static const char* kCam = "{\"snapshot_interval\":900,\"snapshot_resolution\":\"svga\"}";

// One boot of a trial candidate with the Hub's active grant: the load, then
// the Core's T09 decisions (5 s), then the deadline if it did not confirm.
static void trial(const std::string& id, const std::string& json, int mode, long failAt, bool wantReady,
                  const char* what) {
  PB w;
  w.boot();
  w.connect();  // TRIAL, then the Hub's active grant of this connection
  extractedBoot(json, 1, mode, failAt);
  extractedLoad();
  check(extractedReady() == wantReady, id + "-1", std::string(what) + (wantReady ? ": ready" : ": not ready"));
  w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, extractedReady);
  for (int i = 0; i < 5; ++i) {
    g_pbClock += 1000;
    w.validate();
  }
  const bool confirmed = IdfShim::dev().mark_valids == 1 && w.phase() == OtaCodes::kPhaseConfirmed;
  if (wantReady) {
    check(confirmed, id + "-2", "the OTA trial-health decision (T09) confirms");
  } else {
    check(!confirmed && w.phase() == OtaCodes::kPhaseTrial, id + "-2", "T09 does not confirm");
    g_pbClock = Core::kTrialDeadlineMs;
    const Step st = w.validate();
    check(isRow(st, "T10") && st.effect == StepEffect::Restart && IdfShim::dev().mark_valids == 0, id + "-3",
          "T10 rollback at the deadline");
  }
}

int main() {
  // Normal configurations, each with a supported sensor device.
  trial("AR-null", stored("null"), 0, -1, true, "camera:null");
  check(!extractedCameraPresent() && extractedBuilt(), "AR-null-4", "no camera, scheduler built");
  trial("AR-omit", stored(nullptr), 0, -1, true, "camera omitted");
  trial("AR-cam", stored(kCam), 0, -1, true, "configured camera");
  check(extractedCameraPresent(), "AR-cam-4", "camera block applied");
  trial("AR-nosched", stored("{}"), 0, -1, true, "camera without a schedule");
  check(xSchedulerEntries() == 1, "AR-nosched-4", "the configured ds18b20 has its runtime entry");

  // R4c F3: scheduler.cpp's production driver selection (makeDriver). A
  // configured device without a driver (the historical generic_i2c the
  // validator still accepts) gets no runtime entry: the configuration was
  // not applied completely, so T09 must not confirm (Codex R4b's false T09).
  auto devices = [](const std::string& devs, const char* camera) {
    return std::string("{\"config_version\":1,\"node_generation\":\"") + kGen +
           "\",\"power_policy\":\"wired\",\"devices\":{" + devs + "},\"intervals\":{},\"camera\":" + camera + "}";
  };
  trial("AR-i2c", devices("\"bus\":{\"type\":\"generic_i2c\",\"pin\":null}", "null"), 0, -1, false,
        "a configured generic_i2c device without a runtime entry");
  check(xSchedulerEntries() == 0 && extractedBuilt(), "AR-i2c-4",
        "the device was skipped (no entry); the scheduler runs what it built");
  trial("AR-mixed", devices("\"soil\":{\"type\":\"ds18b20\",\"pin\":4},\"bus\":{\"type\":\"generic_i2c\",\"pin\":null}",
                            "null"), 0, -1, false, "a supported and an unsupported device");
  check(xSchedulerEntries() == 1, "AR-mixed-4", "the supported device still runs");
  trial("AR-many", devices("\"soil\":{\"type\":\"ds18b20\",\"pin\":4},\"ph\":{\"type\":\"analog_ph\",\"pin\":34},"
                           "\"lux\":{\"type\":\"bh1750\",\"pin\":null}", "null"), 0, -1, true,
        "three supported devices (1-Wire, analog, I2C)");
  check(xSchedulerEntries() == 3, "AR-many-4", "each has its runtime entry");
  trial("AR-camonly", devices("", kCam), 0, -1, true, "a camera-only configuration (no sensor devices)");
  check(xSchedulerEntries() == 0 && extractedCameraPresent(), "AR-camonly-4", "no entries needed; camera applied");

  // The reported failure (Codex R4 F3): every allocation the camera step
  // makes fails; the scheduler and identity steps are untouched. The
  // property: never ready with the camera block unapplied, and T09 confirms
  // exactly when ready. (A tree whose camera step reads the one shared parse
  // makes no allocation there, so it cannot fail that way: then ready with
  // the camera applied.)
  {
    PB w;
    w.boot();
    w.connect();
    extractedBoot(stored(kCam), 1, 2, 0);
    extractedLoad();
    const bool ready = extractedReady();
    const long camAllocs = extractedAllocs();
    std::printf("INFO camera step: allocations=%ld ready=%d camera_applied=%d\n", camAllocs, ready ? 1 : 0,
                extractedCameraPresent() ? 1 : 0);
    check(!(ready && !extractedCameraPresent()), "AR-camfault-1",
          "camera step allocation failure: never ready with the camera block unapplied (camera step "
          "allocations: " + std::to_string(camAllocs) + ")");
    w.core->bindBoot(&OtaBootEsp::control(w.ev.running), pbClock, kVer, kBuild, extractedReady);
    for (int i = 0; i < 5; ++i) {
      g_pbClock += 1000;
      w.validate();
    }
    const bool confirmed = IdfShim::dev().mark_valids == 1 && w.phase() == OtaCodes::kPhaseConfirmed;
    check(confirmed == (ready && extractedCameraPresent()), "AR-camfault-2",
          "T09 confirms only a completely applied configuration");
  }
  // A camera member that is neither absent, null nor an object.
  trial("AR-cambad", stored("\"svga\""), 0, -1, false, "camera member not an object");
  // The load's parse fails.
  trial("AR-fault", stored(kCam), 1, 0, false, "stored-config parse allocation failure");

  // Every allocation point of the whole load: ready only with the whole
  // configuration applied.
  extractedBoot(stored(kCam), 1, 1, -1);
  extractedLoad();
  const long total = extractedAllocs();
  int partial = 0, notReady = 0;
  for (long n = 0; n < total; ++n) {
    extractedBoot(stored(kCam), 1, 1, n);
    extractedLoad();
    const bool ready = extractedReady();
    if (ready && !(extractedBuilt() && extractedCameraPresent() && extractedIdentityKnown())) ++partial;
    if (!ready) ++notReady;
  }
  std::printf("INFO sweep: %ld load allocations, %d not ready, %d ready with a partial configuration\n", total,
              notReady, partial);
  check(total > 0 && notReady > 0 && partial == 0, "AR-sweep",
        "a fault at each of " + std::to_string(total) + " load allocations: never ready with a partial "
        "configuration (" + std::to_string(notReady) + " not ready)");

  std::printf("app-ready: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
'''


def extract(tree: pathlib.Path) -> str:
    m = (tree / "src/main.cpp").read_text()
    s = (tree / "src/runtime/scheduler.cpp").read_text()
    r = (tree / "src/camera/camera_runtime.cpp").read_text()
    r4 = "static bool applyStoredConfig(" in m
    code = PRELUDE
    code += R.SCHEDULER_DECL % ("bool begin(JsonDocument&);" if r4 else "void begin(const String&);") + "\n"
    # scheduler.cpp's production driver selection and begin() (R4c F3).
    code += R.scheduler_unit(s, r4)
    code += STUBS
    # camera_runtime.cpp's applyConfig, wrapped so the camera step alone can
    # be faulted.
    if r4:
        cam = block(r, "bool CameraRuntime::applyConfig(JsonDocument& doc)")
        code += cam.replace("bool CameraRuntime::applyConfig(", "static bool cameraApply(", 1) + "\n"
        code += ("namespace CameraRuntime { bool applyConfig(JsonDocument& d) {\n"
                 "  const bool was = g_armed; g_armed = g_armCamera || was;\n"
                 "  const bool ok = cameraApply(d); g_armed = was; return ok; } }\n")
        code += "static bool s_configLoaded = false;\nstatic bool s_configApplied = false;\n"
        code += block(m, "static bool applyStoredConfig(") + "\n"
    else:
        cam = block(r, "void CameraRuntime::applyConfig(const String& configJson)")
        code += cam.replace("void CameraRuntime::applyConfig(", "static void cameraApply(", 1) + "\n"
        code += ("namespace CameraRuntime { void applyConfig(const String& j) {\n"
                 "  const bool was = g_armed; g_armed = g_armCamera || was;\n"
                 "  cameraApply(j); g_armed = was; } }\n")
        code += "static bool s_schedulerBuilt = false;\n"
    code += block(m, "static bool appReady()") + "\n"
    load = block(m, "if (ConfigHandler::isProvisioned() && !s_configLoaded)" if r4
                 else "if (ConfigHandler::isProvisioned() && !s_schedulerBuilt)")
    api = API.replace("@LOAD_BLOCK@", load)
    api = api.replace("@LOADED_RESET@", "s_configLoaded = false; s_configApplied = false;" if r4
                      else "s_schedulerBuilt = false;")
    has_clear = "void clear();" in (tree / "src/config/config_identity.h").read_text()
    api = api.replace("@IDENTITY_RESET@", "clear()" if has_clear else "adopt(ConfigIdentity::Identity())")
    return code + api


APP_SOURCES = [
    "src/camera/camera_types.cpp", "src/camera/capture_id.cpp", "src/camera/capture_cache.cpp",
    "src/camera/camera_service.cpp", "src/camera/camera_config.cpp", "src/camera/camera_capability.cpp",
    "src/config/config_identity.cpp",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("ajson")
    ap.add_argument("--tree", default=str(FW))
    ap.add_argument("sources", nargs="+")
    a = ap.parse_args()
    work, tree = pathlib.Path(a.work), pathlib.Path(a.tree).resolve()
    work.mkdir(parents=True, exist_ok=True)
    try:
        code = extract(tree)
    except ValueError as e:
        print(f"extraction failed: {e}")
        return 2
    (work / "app_ready_extracted.cpp").write_text(code)
    (work / "app_ready_driver.cpp").write_text(DRIVER)
    # The application unit (extracted code, camera and identity sources)
    # builds with the Arduino shim (test/shim); the Core side with the IDF shim.
    # NG_HOST_CXXFLAGS: extra compiler flags for both units (e.g. sanitizers).
    extra = os.environ.get("NG_HOST_CXXFLAGS", "").split()
    objs = []
    for src in [work / "app_ready_extracted.cpp", *[tree / s for s in APP_SOURCES]]:
        obj = work / (src.stem + ".o")
        b = subprocess.run(["g++", "-std=c++17", "-w", *extra, "-I", str(FW / "test/shim"), "-I", str(FW / "test"),
                            "-I", str(tree / "include"), "-I", str(tree / "src"), "-isystem", a.ajson,
                            "-c", str(src), "-o", str(obj)], capture_output=True, text=True)
        if b.returncode != 0:
            print(b.stderr[-3000:])
            return 2
        objs.append(str(obj))
    exe = work / "app_ready"
    cc = ["g++", "-std=c++17", "-w", *extra, "-DNG_OTA_EXECUTOR_ESP", "-DNG_OTA_DEFERRED_VALIDATION",
          "-I", str(FW / "src"), "-I", str(FW / "test/idf_shim"), "-I", str(FW / "test"), "-isystem", a.ajson,
          str(work / "app_ready_driver.cpp"), *objs, *a.sources, "-o", str(exe)]
    b = subprocess.run(cc, cwd=FW, capture_output=True, text=True)
    if b.returncode != 0:
        print(b.stderr[-3000:])
        return 2
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
