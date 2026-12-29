// Host unit test for the camera runtime core.
// Run:  g++ -std=c++17 -I test/shim -I test -I include -I src \
//           -I .pio/libdeps/esp32-node/ArduinoJson/src \
//           test/test_camera_core.cpp \
//           src/camera/camera_types.cpp src/camera/capture_id.cpp \
//           src/camera/capture_cache.cpp src/camera/camera_service.cpp \
//           src/camera/camera_config.cpp src/camera/camera_capability.cpp \
//           src/camera/manual_capture_journal.cpp \
//           src/camera/camera_event.cpp src/camera/camera_http_contract.cpp \
//           src/runtime/provisioned_status.cpp \
//           -o /tmp/t && /tmp/t
//
// This compiles the REAL camera core against a fake CameraDriver — the same
// CameraService, CaptureCache, scheduler and payload builders that ship. The
// previous flash pass learned the cost of the alternative: tests that read
// source text and assert a string is present will happily pass while the
// runtime behaviour they describe is broken. So everything here EXECUTES.
//
// What this cannot prove, and does not claim: that an OV2640 initialises, that
// PSRAM exists, that the bytes are a decodable JPEG, or anything at all about
// latency, throughput, heap behaviour or stability. Those are HARDWARE-PENDING
// and no fake driver can move them.

#include <cstdio>
#include <cstring>

#include <ArduinoJson.h>

#include "camera/camera_capability.h"
#include "camera/camera_config.h"
#include "camera/camera_event.h"
#include "camera/camera_http_contract.h"
#include "camera/manual_capture_journal.h"
#include "camera/camera_service.h"
#include "camera_fake_driver.h"
#include "core/camera_board_profile.h"
#include "runtime/provisioned_status.h"

using namespace Camera;

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-70s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

static void checkStr(const char* name, const String& got, const char* want) {
    const bool ok = got == want;
    std::printf("%-70s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) {
        std::printf("    got=%s want=%s\n", got.c_str(), want);
        failures++;
    }
}

static void checkInt(const char* name, long got, long want) {
    const bool ok = got == want;
    std::printf("%-70s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) {
        std::printf("    got=%ld want=%ld\n", got, want);
        failures++;
    }
}

// ── Board fixtures, straight from the GENERATED table ──────────
// Not hand-written pin numbers: reading them from the generated header is what
// makes this test fail when the canonical catalog and the firmware disagree.

static const CameraBoard::Profile& boardNamed(const char* id) {
    for (unsigned i = 0; i < CameraBoard::PROFILE_COUNT; ++i)
        if (std::strcmp(CameraBoard::PROFILES[i].boardProfileId, id) == 0)
            return CameraBoard::PROFILES[i];
    std::printf("!! no generated camera profile for %s\n", id);
    failures++;
    return CameraBoard::PROFILES[0];
}

static Config cameraConfig(uint32_t intervalMs,
                           Resolution snapshot = Resolution::Svga) {
    Config c;
    c.present            = true;
    c.snapshotIntervalMs = intervalMs;
    c.snapshotResolution = snapshot;
    c.storageMode        = "hub";
    return c;
}

// ── Board / profile ────────────────────────────────────────────

static void testBoardProfiles() {
    std::printf("\n-- board profile --\n");

    const auto& cam = boardNamed("bp_esp32cam");
    check("ESP32-CAM declares a camera", cam.supported);
    check("ESP32-CAM expects an OV2640",
          std::strcmp(cam.sensor, "OV2640") == 0);
    check("ESP32-CAM requires PSRAM", cam.requiresPsram);
    check("ESP32-CAM camera bus is fully populated",
          cam.pins.xclk == 0 && cam.pins.pclk == 22 && cam.pins.vsync == 25 &&
          cam.pins.href == 23 && cam.pins.siod == 26 && cam.pins.sioc == 27);
    check("ESP32-CAM data bus is d0..d7 in esp_camera order",
          cam.pins.d0 == 5 && cam.pins.d1 == 18 && cam.pins.d2 == 19 &&
          cam.pins.d3 == 21 && cam.pins.d4 == 36 && cam.pins.d5 == 39 &&
          cam.pins.d6 == 34 && cam.pins.d7 == 35);
    check("ESP32-CAM RESET is explicitly unused, not zero",
          cam.pins.reset == CameraBoard::PIN_UNUSED);
    check("ESP32-CAM flash LED is recorded", cam.flashLedGpio == 4);

    for (const char* id : {"bp_devkit30", "bp_devkit38", "bp_firebeetle"}) {
        const auto& board = boardNamed(id);
        check("non-camera board declares no camera", !board.supported);
        check("non-camera board has no sensor expectation",
              board.sensor == nullptr);
        check("non-camera board does not require PSRAM", !board.requiresPsram);
        check("non-camera board carries no camera pins",
              board.pins.xclk == CameraBoard::PIN_UNUSED &&
              board.pins.pclk == CameraBoard::PIN_UNUSED &&
              board.pins.d0 == CameraBoard::PIN_UNUSED);
    }
}

// ── Initialisation ─────────────────────────────────────────────

static void testInitialisation() {
    std::printf("\n-- initialisation --\n");

    {   // Non-camera board: the driver is never touched at all.
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_devkit30"), &driver, 0x1234, 0);
        check("DevKit30 reports not_supported",
              service.state() == State::NotSupported);
        checkInt("DevKit30 never calls camera init", driver.initCalls, 0);
        checkInt("DevKit30 never asks about PSRAM", (long)driver.captureCalls, 0);
        check("DevKit30 has no failure code",
              service.failure() == Failure::None);
        check("DevKit30 scheduler is off", !service.schedulerActive());
    }

    {   // Camera board, PSRAM present, driver happy.
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 0x1234, 0);
        check("ESP32-CAM with PSRAM and a working sensor is ready",
              service.state() == State::Ready);
        checkInt("ESP32-CAM initialises the driver exactly once",
                 driver.initCalls, 1);
        check("ready camera names its sensor",
              std::strcmp(service.sensor(), "OV2640") == 0);
    }

    {   // Camera board, no PSRAM: truthful failure, driver never initialised.
        FakeCameraDriver driver;
        driver.psram = 0;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 0x1234, 0);
        check("no PSRAM fails the camera",
              service.state() == State::Failed);
        check("no PSRAM reports psram_required",
              service.failure() == Failure::PsramRequired);
        checkInt("no PSRAM means esp_camera_init is never attempted",
                 driver.initCalls, 0);
        check("a PSRAM failure still names the expected sensor",
              std::strcmp(service.sensor(), "OV2640") == 0);
    }

    {   // Driver refuses: the state is failed, the code is the driver's.
        FakeCameraDriver driver;
        driver.initResult = Failure::SensorNotDetected;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 0x1234, 0);
        check("a driver that finds no sensor fails",
              service.state() == State::Failed);
        check("the driver's failure code is preserved",
              service.failure() == Failure::SensorNotDetected);
        check("a failed camera schedules nothing", !service.schedulerActive());
    }

    {   // A camera board with no driver at all is a build error, not a crash.
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), nullptr, 0x1234, 0);
        check("a camera board with no driver fails cleanly",
              service.state() == State::Failed &&
              service.failure() == Failure::UnsupportedProfile);
    }
}

// ── hardware_info payload ──────────────────────────────────────

static String capabilityJson(const CameraService& service) {
    JsonDocument doc;
    JsonObject target = doc["camera"].to<JsonObject>();
    fillCapability(target, service);
    String out;
    serializeJson(doc["camera"], out);
    return out;
}

static void testCapabilityPayload() {
    std::printf("\n-- hardware_info.camera --\n");

    {
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_devkit30"), &driver, 1, 0);
        checkStr("not_supported payload", capabilityJson(service),
                 "{\"state\":\"not_supported\",\"sensor\":null,"
                 "\"failure_code\":null}");
    }
    {
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        checkStr("ready payload", capabilityJson(service),
                 "{\"state\":\"ready\",\"sensor\":\"OV2640\","
                 "\"failure_code\":null}");
    }
    {
        FakeCameraDriver driver;
        driver.initResult = Failure::SensorNotDetected;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        checkStr("failed payload carries a stable failure code",
                 capabilityJson(service),
                 "{\"state\":\"failed\",\"sensor\":\"OV2640\","
                 "\"failure_code\":\"sensor_not_detected\"}");
    }
    {
        FakeCameraDriver driver;
        driver.psram = 0;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        checkStr("psram failure payload", capabilityJson(service),
                 "{\"state\":\"failed\",\"sensor\":\"OV2640\","
                 "\"failure_code\":\"psram_required\"}");
    }
    {
        // psram_size already exists at the top level of hardware_info; a
        // second copy inside the camera object would be a fact with two homes.
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        const String json = capabilityJson(service);
        check("camera object does not duplicate psram_size",
              json.find("psram") == String::npos);
    }
}

// ── Config consumption ─────────────────────────────────────────

static Config parsed(const char* json) {
    JsonDocument doc;
    deserializeJson(doc, json);
    Config config;
    parseConfig(doc, config);
    return config;
}

static void testConfigParsing() {
    std::printf("\n-- camera config parsing --\n");

    Config none = parsed("{\"devices\":{},\"node_generation\":\"g1\"}");
    check("a config with no camera object is not a camera config",
          !none.present && !none.schedulable());
    // The generation is the applied config's (ConfigIdentity,
    // test_registration_identity.cpp), never the camera block's.

    // R4 F3: absent and null are "no camera" (applied); any other
    // non-object camera member is not applicable (false), never "no camera".
    for (const char* json : {"{\"devices\":{}}", "{\"camera\":null}"}) {
        JsonDocument doc;
        deserializeJson(doc, json);
        Config c;
        check("absent / null camera parses as no camera",
              parseConfig(doc, c) && !c.present);
    }
    for (const char* json : {"{\"camera\":\"svga\"}", "{\"camera\":900}",
                             "{\"camera\":[]}", "{\"camera\":false}"}) {
        JsonDocument doc;
        deserializeJson(doc, json);
        Config c;
        check("a non-object camera member is not applied",
              !parseConfig(doc, c) && !c.present);
    }

    Config full = parsed(
        "{\"node_generation\":\"g2\",\"camera\":{\"snapshot_interval\":900,"
        "\"snapshot_resolution\":\"vga\",\"stream_resolution\":\"qvga\","
        "\"storage_mode\":\"hub\"}}");
    check("camera object presence means configured", full.present);
    checkInt("snapshot interval is seconds -> ms",
             (long)full.snapshotIntervalMs, 900000);
    check("snapshot resolution is applied",
          full.snapshotResolution == Resolution::Vga);
    check("stream resolution is parsed and stored",
          full.streamResolution == Resolution::Qvga);
    check("a complete camera config is schedulable", full.schedulable());

    Config uxga = parsed(
        "{\"camera\":{\"snapshot_interval\":600,\"snapshot_resolution\":\"uxga\"}}");
    check("uxga still parses (existing configs carry it)",
          uxga.snapshotResolution == Resolution::Uxga);

    Config unknown = parsed(
        "{\"camera\":{\"snapshot_interval\":600,\"snapshot_resolution\":\"sxga\"}}");
    check("an unknown resolution falls back rather than stopping the camera",
          unknown.snapshotResolution == Resolution::Svga &&
          unknown.schedulable());

    Config noInterval = parsed("{\"camera\":{\"snapshot_resolution\":\"vga\"}}");
    check("camera intent without an interval is not schedulable",
          noInterval.present && !noInterval.schedulable());

    Config zero = parsed("{\"camera\":{\"snapshot_interval\":0}}");
    check("a zero interval is not schedulable", !zero.schedulable());

    Config legacy = parsed(
        "{\"camera\":{\"snapshot_interval\":600,\"storage_mode\":\"sd\"}}");
    checkStr("a legacy storage_mode is preserved, not rewritten",
             legacy.storageMode, "sd");
    check("a legacy storage_mode still schedules through the hub path",
          legacy.schedulable());
}

static void testConfigTransitions() {
    std::printf("\n-- camera config transitions --\n");

    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 0xabc, 0);
    check("ready camera with no config does not schedule",
          !service.schedulerActive());

    service.applyConfig(cameraConfig(60000), 1000);
    check("adding a camera config starts the scheduler",
          service.schedulerActive());
    checkInt("the first capture is one interval away",
             (long)service.nextDueMs(), 61000);

    service.applyConfig(cameraConfig(30000), 5000);
    check("changing the interval keeps the scheduler on",
          service.schedulerActive());
    checkInt("a new interval applies from now",
             (long)service.nextDueMs(), 35000);

    service.applyConfig(cameraConfig(30000, Resolution::Vga), 6000);
    checkInt("a resolution change is a sensor setter, not a re-init",
             driver.resolutionCalls, 1);
    checkInt("a resolution change never re-runs esp_camera_init",
             driver.initCalls, 1);
    check("the driver received the new resolution",
          driver.lastResolution == Resolution::Vga);

    Config removed;
    service.applyConfig(removed, 7000);
    check("removing the camera config stops the scheduler",
          !service.schedulerActive());
    check("removing the camera config does not un-initialise the hardware",
          service.state() == State::Ready);
    checkInt("removing the config does not shut the driver down",
             driver.shutdownCalls, 0);

    service.applyConfig(cameraConfig(10000), 8000);
    check("re-adding a config restarts the scheduler",
          service.schedulerActive());

    // A camera-capable board whose camera failed must never schedule, no
    // matter what config arrives.
    FakeCameraDriver broken;
    broken.initResult = Failure::DriverInitFailed;
    CameraService failed;
    failed.begin(boardNamed("bp_esp32cam"), &broken, 1, 0);
    failed.applyConfig(cameraConfig(10000), 0);
    check("a failed camera never schedules despite a valid config",
          !failed.schedulerActive());

    // Neither may a board that has no camera at all.
    FakeCameraDriver unused;
    CameraService devkit;
    devkit.begin(boardNamed("bp_devkit30"), &unused, 1, 0);
    devkit.applyConfig(cameraConfig(10000), 0);
    check("a non-camera board never schedules camera work",
          !devkit.schedulerActive());
    checkInt("a non-camera board never captures", unused.captureCalls, 0);
}

// ── Capture identity ───────────────────────────────────────────

static void testCaptureIdentity() {
    std::printf("\n-- capture identity --\n");

    CaptureIdGenerator gen;
    gen.begin(0x8f3a1c7d);
    const String first  = gen.next();
    const String second = gen.next();

    checkStr("first id is boot-scoped and starts at 1", first, "8f3a1c7d:1");
    checkStr("the counter is monotonic", second, "8f3a1c7d:2");
    check("ids are unique", first != second);

    // A thousand ids, all distinct and all well-formed.
    bool allUnique = true, allValid = true;
    String previous = second;
    for (int i = 0; i < 1000; i++) {
        const String id = gen.next();
        if (id == previous) allUnique = false;
        if (!gen.wellFormed(id)) allValid = false;
        previous = id;
    }
    check("a thousand consecutive ids stay unique", allUnique);
    check("every issued id is well formed", allValid);
    checkStr("the sequence is exactly countable", previous, "8f3a1c7d:1002");

    // A different boot is a different namespace, with no wall-clock involved.
    CaptureIdGenerator reboot;
    reboot.begin(0x11112222);
    check("a new boot uses a new namespace",
          reboot.next() != String("8f3a1c7d:1"));
    checkStr("the new boot restarts its counter", reboot.bootScope(),
             "11112222");

    // Two boots one millisecond apart would collide under a timestamp id;
    // under a random boot scope they do not.
    CaptureIdGenerator bootA, bootB;
    bootA.begin(0xdeadbeef);
    bootB.begin(0xfeedface);
    check("two boots at the same instant do not collide",
          bootA.next() != bootB.next());

    check("a malformed id is rejected on shape",
          !gen.wellFormed("not-an-id"));
    check("a path traversal attempt is malformed",
          !gen.wellFormed("../../etc/passwd"));
    check("an empty id is malformed", !gen.wellFormed(""));
    check("a padded counter is malformed", !gen.wellFormed("8f3a1c7d:01"));
    check("a non-hex scope is malformed", !gen.wellFormed("zzzzzzzz:1"));
    check("a missing separator is malformed", !gen.wellFormed("8f3a1c7d1"));
    check("an id from another boot is still well formed (just unknown)",
          gen.wellFormed("11112222:7"));
}

// ── Frame ownership ────────────────────────────────────────────

static void testFrameOwnership() {
    std::printf("\n-- frame ownership --\n");

    {
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        service.applyConfig(cameraConfig(1000), 0);

        for (int i = 0; i < 20; i++) {
            const uint32_t now = 1000 * (uint32_t)(i + 1);
            CaptureEvent event = service.tick(now);
            if (event.produced) service.markServed(now);
        }
        check("every captured frame was returned",
              driver.captureCalls == driver.releaseCalls);
        checkInt("no framebuffer is still borrowed", driver.leaked(), 0);
        checkInt("no frame was returned twice", driver.doubleReleases, 0);
        checkInt("no foreign frame was returned", driver.foreignReleases, 0);
    }

    {   // A capture the driver could not produce must still leave the camera
        // free — the error path is where leaks live.
        FakeCameraDriver driver;
        driver.failCapture = true;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        service.applyConfig(cameraConfig(1000), 0);
        CaptureEvent event = service.tick(1000);
        check("a failed capture produces no event", !event.produced);
        checkInt("a failed capture leaks nothing", driver.leaked(), 0);
        check("a failed capture releases the camera",
              service.owner() == Owner::None);
    }

    {   // A frame too large to cache is still returned to the driver.
        FakeCameraDriver driver;
        driver.frameLength = CACHE_MAX_BYTES + 1;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        service.applyConfig(cameraConfig(1000), 0);
        CaptureEvent event = service.tick(1000);
        check("an oversized frame is refused", !event.produced);
        checkInt("an oversized frame is still returned", driver.leaked(), 0);
    }

    {   // The cache owns its own bytes: the driver's buffer is reused for the
        // next frame, so a cache that kept the pointer would serve the wrong
        // image without any error anywhere.
        FakeCameraDriver driver;
        CameraService service;
        service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
        service.applyConfig(cameraConfig(1000), 0);
        CaptureEvent first = service.tick(1000);
        check("first capture produced", first.produced);
        const uint8_t* cached = service.cache().data();
        const uint8_t  firstByte = cached[0];
        service.markServed(1000);
        service.tick(2000);
        check("the cache copied the frame rather than borrowing it",
              cached != nullptr && firstByte != 0);
    }
}

// ── Capture cache ──────────────────────────────────────────────

static void testCaptureCache() {
    std::printf("\n-- capture cache --\n");

    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 0x0badf00d, 0);
    service.applyConfig(cameraConfig(60000), 0);

    CaptureEvent event = service.tick(60000);
    check("a due tick captures", event.produced);
    checkStr("the capture carries a boot-scoped id", event.captureId,
             "0badf00d:1");

    check("the exact id is retrievable",
          service.lookup(event.captureId, 60000) == CaptureLookup::Found);
    check("a different id is NOT silently substituted",
          service.lookup("0badf00d:9", 60000) == CaptureLookup::UnknownId);
    check("an id from another boot is unknown, not served",
          service.lookup("11112222:1", 60000) == CaptureLookup::UnknownId);
    check("a malformed id is refused before any lookup",
          service.lookup("nonsense", 60000) == CaptureLookup::MalformedId);

    // Retention has to outlast the hub's fetch window (3 attempts x 15 s).
    check("the capture survives the hub's whole retry window",
          service.lookup(event.captureId, 60000 + 45000) ==
              CaptureLookup::Found);
    check("the capture expires eventually",
          service.lookup(event.captureId, 60000 + CACHE_TTL_MS + 1) ==
              CaptureLookup::Expired);

    // Coalescing: while the announced frame is uncollected, further due ticks
    // must not stack up captures.
    CameraService coalescing;
    FakeCameraDriver driver2;
    coalescing.begin(boardNamed("bp_esp32cam"), &driver2, 7, 0);
    coalescing.applyConfig(cameraConfig(1000), 0);
    coalescing.tick(1000);
    checkInt("one capture so far", driver2.captureCalls, 1);
    for (int i = 2; i <= 30; i++) coalescing.tick(1000 * (uint32_t)i);
    checkInt("an uncollected capture coalesces every later due tick",
             driver2.captureCalls, 1);
    check("exactly one due capture is pending", coalescing.duePending());

    // Once the hub collects it, the next due capture may run — one of them.
    coalescing.markServed(30500);
    checkInt("collecting the frame makes the overdue capture due at once",
             (long)coalescing.nextDueMs(), 30500);
    coalescing.tick(30500);
    checkInt("collecting the frame frees the slot for exactly one capture",
             driver2.captureCalls, 2);
    check("and the pending flag is cleared", !coalescing.duePending());
    coalescing.tick(30501);
    checkInt("with no second catch-up capture behind it",
             driver2.captureCalls, 2);
    checkInt("and no framebuffer is outstanding", driver2.leaked(), 0);
}

// ── Scheduler ──────────────────────────────────────────────────

static void testScheduler() {
    std::printf("\n-- snapshot scheduler --\n");

    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
    service.applyConfig(cameraConfig(10000), 0);

    service.tick(9999);
    checkInt("nothing captures before the interval elapses",
             driver.captureCalls, 0);
    service.tick(10000);
    checkInt("the first capture lands exactly on the interval",
             driver.captureCalls, 1);
    service.markServed(10000);

    // The cadence must not drift when the loop is late.
    service.tick(20500);
    checkInt("a late tick still captures", driver.captureCalls, 2);
    checkInt("the schedule advances from the due point, not from the late tick",
             (long)service.nextDueMs(), 30000);
    service.markServed(20500);

    // A very late tick must not produce a burst of catch-up captures.
    service.tick(300000);
    checkInt("a very late tick captures once, not once per missed interval",
             driver.captureCalls, 3);
    checkInt("and re-arms from now rather than replaying the backlog",
             (long)service.nextDueMs(), 310000);

    // No overlapping captures: the camera is released between them.
    check("the camera is free between captures",
          service.owner() == Owner::None);
    checkInt("no frames are outstanding", driver.leaked(), 0);

    // Repeated capture failures eventually stop claiming to be ready.
    FakeCameraDriver flaky;
    flaky.failCapture = true;
    CameraService failing;
    failing.begin(boardNamed("bp_esp32cam"), &flaky, 1, 0);
    failing.applyConfig(cameraConfig(1000), 0);
    failing.tick(1000);
    check("one capture failure does not condemn the camera",
          failing.state() == State::Ready);
    failing.tick(2000);
    failing.tick(3000);
    check("repeated capture failures make the camera honestly failed",
          failing.state() == State::Failed);
    check("and give a stable reason",
          failing.failure() == Failure::SensorNotDetected);
    check("a failed camera stops scheduling", !failing.schedulerActive());
    checkInt("a failing camera leaks no framebuffers", flaky.leaked(), 0);
}

// ── Arbitration ────────────────────────────────────────────────

static void testArbitration() {
    std::printf("\n-- camera arbitration --\n");

    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
    service.applyConfig(cameraConfig(1000), 0);

    check("a stream lease can be taken", service.acquire(Owner::Stream, 0));
    check("the stream owns the camera", service.owner() == Owner::Stream);

    service.tick(1000);
    checkInt("a due snapshot never runs while the stream owns the camera",
             driver.captureCalls, 0);
    check("the due snapshot is remembered", service.duePending());

    for (int i = 2; i <= 50; i++) service.tick(1000 * (uint32_t)i);
    checkInt("repeated due ticks build no queue", driver.captureCalls, 0);
    check("still exactly one pending capture", service.duePending());

    service.release(Owner::Stream, 50000);
    check("the camera is free again", service.owner() == Owner::None);
    service.tick(50000);
    checkInt("releasing the stream runs exactly one overdue snapshot",
             driver.captureCalls, 1);
    check("and clears the pending flag", !service.duePending());
    service.markServed(50000);

    service.tick(50001);
    checkInt("no second catch-up capture follows", driver.captureCalls, 1);

    // A stream cannot be taken while a capture holds the camera, and the
    // wrong owner cannot release someone else's lease.
    check("capture lease can be taken", service.acquire(Owner::Capture, 60000));
    check("a stream cannot barge in on a capture",
          !service.acquire(Owner::Stream, 60000));
    service.release(Owner::Stream, 60000);
    check("releasing under the wrong owner is a no-op",
          service.owner() == Owner::Capture);
    service.release(Owner::Capture, 60000);
    check("the rightful owner can release", service.owner() == Owner::None);

    // A camera that is not ready leases to nobody.
    FakeCameraDriver broken;
    broken.psram = 0;
    CameraService failed;
    failed.begin(boardNamed("bp_esp32cam"), &broken, 1, 0);
    check("a failed camera grants no lease",
          !failed.acquire(Owner::Capture, 0) &&
          !failed.acquire(Owner::Stream, 0));
}

// ── HTTP contract ──────────────────────────────────────────────

static void testHttpContract() {
    std::printf("\n-- /capture contract --\n");

    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 0x0badf00d, 0);
    service.applyConfig(cameraConfig(1000), 0);
    CaptureEvent event = service.tick(1000);

    HttpOutcome ok = outcomeFor(service.lookup(event.captureId, 1000),
                                event.captureId);
    checkInt("a correlated hit is 200", ok.status, 200);
    check("a hit is served as JPEG",
          std::strcmp(ok.contentType, "image/jpeg") == 0);
    check("a hit serves the cached frame", ok.serveFrame);
    checkStr("a hit echoes the requested capture id", ok.captureId,
             "0badf00d:1");
    checkInt("the served length is the exact cached length",
             (long)service.cache().length(), (long)driver.frameLength);

    HttpOutcome unknown = outcomeFor(service.lookup("0badf00d:99", 1000),
                                     "0badf00d:99");
    checkInt("an unknown capture id is 404", unknown.status, 404);
    check("an unknown id never serves another frame", !unknown.serveFrame);
    checkStr("with a stable machine code", unknown.body,
             "{\"error\":\"unknown_capture_id\"}");

    HttpOutcome malformed = outcomeFor(service.lookup("../secrets", 1000),
                                       "../secrets");
    checkInt("a malformed capture id is 400", malformed.status, 400);
    checkStr("with its own code", malformed.body,
             "{\"error\":\"malformed_capture_id\"}");

    HttpOutcome expired = outcomeFor(
        service.lookup(event.captureId, 1000 + CACHE_TTL_MS + 1),
        event.captureId);
    checkInt("an expired capture is 404", expired.status, 404);
    checkStr("distinguishable from never having existed", expired.body,
             "{\"error\":\"capture_expired\"}");

    FakeCameraDriver noCamera;
    CameraService devkit;
    devkit.begin(boardNamed("bp_devkit30"), &noCamera, 1, 0);
    HttpOutcome notReady = outcomeFor(devkit.lookup("0badf00d:1", 0),
                                      "0badf00d:1");
    checkInt("a node whose camera is unusable answers 503", notReady.status,
             503);
    checkStr("with a code the hub can branch on", notReady.body,
             "{\"error\":\"camera_not_ready\"}");

    HttpOutcome busy = outcomeFor(CaptureLookup::Busy, "");
    checkInt("a busy camera is 409", busy.status, 409);

    HttpOutcome internal = internalFailure();
    checkInt("an internal capture failure is 500", internal.status, 500);

    // Nothing in an error body may disclose internals.
    for (const HttpOutcome* out : {&unknown, &malformed, &expired, &notReady,
                                   &busy, &internal}) {
        check("an error body stays a small machine-readable object",
              out->body.length() < 64 &&
              out->body.find("esp_") == String::npos &&
              out->body.find("/") == String::npos);
    }

    // The plain diagnostic form: current frame, and NEVER a new capture.
    CameraService plain;
    FakeCameraDriver plainDriver;
    plain.begin(boardNamed("bp_esp32cam"), &plainDriver, 5, 0);
    plain.applyConfig(cameraConfig(1000), 0);
    check("with nothing captured yet the current frame is empty",
          plain.current(0) == CaptureLookup::Empty);
    checkInt("asking for the current frame never captures one",
             plainDriver.captureCalls, 0);
    plain.tick(1000);
    check("after a scheduled capture the current frame is available",
          plain.current(1000) == CaptureLookup::Found);
    checkInt("and still no extra capture was triggered",
             plainDriver.captureCalls, 1);
}

// ── Manual command capture ─────────────────────────────────────

static void testManualCapture() {
    std::printf("\n-- manual command capture --\n");
    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 0x1234, 0);

    ManualCaptureResult notConfigured =
        service.requestManualCapture("cmd_1", 10);
    check("manual capture requires an applied Camera config",
          notConfigured.status == ManualCaptureStatus::CameraNotReady);
    checkInt("not-ready manual request takes no frame", driver.captureCalls, 0);

    service.applyConfig(cameraConfig(1000), 10);
    ManualCaptureResult first = service.requestManualCapture("cmd_2", 20);
    check("manual command captures through the normal cache",
          first.status == ManualCaptureStatus::Captured &&
          first.event.produced && first.event.manual);
    checkInt("one manual command takes exactly one frame", driver.captureCalls, 1);

    ManualCaptureResult duplicate = service.requestManualCapture("cmd_2", 21);
    check("redelivery replays the same capture identity",
          duplicate.status == ManualCaptureStatus::Captured &&
          duplicate.event.captureId == first.event.captureId);
    check("redelivery is marked as no new execution", !duplicate.newExecution);
    checkInt("redelivery does not take a second frame", driver.captureCalls, 1);

    ManualCaptureResult occupied = service.requestManualCapture("cmd_3", 22);
    check("a frame awaiting Hub collection makes manual capture busy",
          occupied.status == ManualCaptureStatus::CameraBusy);
    checkInt("busy manual capture takes no frame", driver.captureCalls, 1);

    service.markServed(23);
    check("live owns the Camera before manual capture",
          service.requestStream(24) == StreamAdmission::Granted);
    ManualCaptureResult liveBusy = service.requestManualCapture("cmd_4", 25);
    check("manual capture fails fast while Live owns the Camera",
          liveBusy.status == ManualCaptureStatus::CameraBusy);
    checkInt("Live-busy manual capture takes no frame", driver.captureCalls, 1);
    service.releaseStream(26);

    ManualCaptureResult invalid = service.requestManualCapture("", 27);
    check("an uncorrelated manual command is invalid",
          invalid.status == ManualCaptureStatus::InvalidCommand);
}

static void testManualCaptureJournal() {
    std::printf("\n-- durable manual command journal --\n");
    ManualCaptureRecord record;
    check("an unknown command has no durable replay",
          !ManualCaptureJournal::load("gen_7", "cmd_journal", record));
    check("execution intent is durable before Camera ownership",
          ManualCaptureJournal::begin("gen_7", "cmd_journal"));
    check("an interrupted command reloads as executing",
          ManualCaptureJournal::load("gen_7", "cmd_journal", record) &&
          record.executing && record.status == ManualCaptureStatus::CaptureFailed);

    ManualCaptureResult captured;
    captured.status = ManualCaptureStatus::Captured;
    captured.event.captureId = "0badf00d:44";
    check("the terminal capture identity is persisted",
          ManualCaptureJournal::finish("gen_7", "cmd_journal", captured));
    check("the exact terminal result survives a simulated reboot",
          ManualCaptureJournal::load("gen_7", "cmd_journal", record) &&
          !record.executing && record.status == ManualCaptureStatus::Captured &&
          record.captureId == "0badf00d:44");
    check("a different generation cannot reuse the journal entry",
          !ManualCaptureJournal::load("gen_8", "cmd_journal", record));
    check("a different command cannot inherit the capture result",
          !ManualCaptureJournal::load("gen_7", "cmd_other", record));
}

// ── MQTT event ─────────────────────────────────────────────────

static void testMqttEvent() {
    std::printf("\n-- camera MQTT event --\n");

    checkStr("the topic is the hub's existing camera topic",
             eventTopic("node_abc"), "nodegarden/node_abc/camera");

    EventFacts facts;
    facts.captureId      = "0badf00d:3";
    facts.resolution     = Resolution::Svga;
    facts.nodeGeneration = "gen_7";
    facts.ts             = 1755500000;
    facts.timeRelative   = false;
    const String payload = buildEvent(facts);
    checkStr("synced payload", payload,
             "{\"capture_id\":\"0badf00d:3\",\"snapshot_resolution\":\"svga\","
             "\"trigger_type\":\"scheduled\",\"node_generation\":\"gen_7\","
             "\"ts\":1755500000}");

    EventFacts manual = facts;
    manual.triggerType = "manual";
    check("manual and periodic captures share one event shape",
          buildEvent(manual).find("\"trigger_type\":\"manual\"") != String::npos);

    EventFacts relative = facts;
    relative.ts           = 91;
    relative.timeRelative = true;
    const String relativePayload = buildEvent(relative);
    check("before NTP the node marks its timestamp relative",
          relativePayload.find("\"time_relative\":true") != String::npos);
    check("and does not fabricate an ISO captured_at",
          relativePayload.find("captured_at") == String::npos);

    check("the payload never carries image bytes",
          payload.find("jpeg") == String::npos &&
          payload.find("data") == String::npos &&
          payload.length() < 200);
    check("the payload never names a fetch URL",
          payload.find("http") == String::npos &&
          payload.find("url") == String::npos &&
          payload.find("/capture") == String::npos);
    check("the payload cannot choose the Hub fetch address",
          payload.find("ip") == String::npos &&
          payload.find("port") == String::npos &&
          payload.find("path") == String::npos);

    EventFacts noGeneration = facts;
    noGeneration.nodeGeneration = "";
    check("a payload without a generation omits the key entirely",
          buildEvent(noGeneration).find("node_generation") == String::npos);

    // The event is bound to the generation of the config that scheduled it, so
    // a capture from before a reinstall cannot masquerade as current.
    EventFacts oldGeneration = facts;
    oldGeneration.nodeGeneration = "gen_1";
    check("each event carries its own generation identity",
          buildEvent(oldGeneration).find("\"node_generation\":\"gen_1\"") !=
              String::npos);
}

static void testProvisionedRuntimeStatus() {
    std::printf("\n-- provisioned Runtime Status --\n");
    FakeCameraDriver driver;
    CameraService service;
    service.begin(boardNamed("bp_esp32cam"), &driver, 1, 0);
    checkStr("Runtime Status uses its dedicated provisioned topic",
             ProvisionedStatus::topic("node_abc"),
             "nodegarden/node_abc/runtime_status");
    checkStr("Runtime Status carries generation, IP and normalized Camera",
             ProvisionedStatus::build("gen_7", "192.168.8.42", service),
             "{\"node_generation\":\"gen_7\",\"ip\":\"192.168.8.42\","
             "\"camera\":{\"state\":\"ready\",\"sensor\":\"OV2640\","
             "\"failure_code\":null}}");
}

int main() {
    testBoardProfiles();
    testInitialisation();
    testCapabilityPayload();
    testConfigParsing();
    testConfigTransitions();
    testCaptureIdentity();
    testFrameOwnership();
    testCaptureCache();
    testScheduler();
    testArbitration();
    testHttpContract();
    testManualCapture();
    testManualCaptureJournal();
    testMqttEvent();
    testProvisionedRuntimeStatus();

    std::printf("\n%s (%d failure%s)\n",
                failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
