// Host unit test for the camera live-stream contract.
// Run:  g++ -std=c++17 -I test/shim -I test -I include -I src \
//           -I .pio/libdeps/esp32-node/ArduinoJson/src \
//           test/test_camera_stream.cpp \
//           src/camera/camera_types.cpp src/camera/capture_id.cpp \
//           src/camera/capture_cache.cpp src/camera/camera_service.cpp \
//           src/camera/camera_stream.cpp src/camera/camera_http_contract.cpp \
//           -o /tmp/t && /tmp/t
//
// This runs the REAL StreamSession against the REAL CameraService and a fake
// driver that counts every framebuffer it hands out. The things that can go
// wrong in a live view are all resource questions — a frame kept, a lease not
// returned, a second viewer joining the first one's socket, a snapshot queue
// growing behind the stream — so every assertion here is about what the code
// DID, not about what it says.
//
// What this cannot prove, and does not claim: that an OV2640 produces frames,
// how fast, how large, or for how long. No frame rate appears anywhere below.

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "camera/camera_http_contract.h"
#include "camera/camera_service.h"
#include "camera/camera_stream.h"
#include "camera_fake_driver.h"

using namespace Camera;

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-70s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

// ---------------------------------------------------------------------------
// A sink that records bytes and can fail or disconnect on command.
// ---------------------------------------------------------------------------
class RecordingSink : public StreamSink {
  public:
    bool   connectedFlag = true;
    bool   failWrites    = false;
    int    failAfterWrites = -1;   // -1 = never
    int    writes        = 0;
    int    closes        = 0;
    std::string bytes;

    bool connected() const override { return connectedFlag; }

    bool write(const uint8_t* data, size_t length) override {
        if (failWrites) return false;
        if (failAfterWrites >= 0 && writes >= failAfterWrites) return false;
        writes++;
        bytes.append((const char*)data, length);
        return true;
    }

    void close() override { closes++; connectedFlag = false; }

    size_t count(const std::string& needle) const {
        size_t n = 0, pos = 0;
        while ((pos = bytes.find(needle, pos)) != std::string::npos) { n++; pos += needle.size(); }
        return n;
    }
};

static const CameraBoard::Profile& boardNamed(const char* id) {
    for (unsigned i = 0; i < CameraBoard::PROFILE_COUNT; ++i)
        if (std::strcmp(CameraBoard::PROFILES[i].boardProfileId, id) == 0)
            return CameraBoard::PROFILES[i];
    std::printf("board profile %s is missing from the generated table\n", id);
    failures++;
    return CameraBoard::PROFILES[0];
}

static Config streamConfig(uint32_t intervalMs = 0) {
    Config config;
    config.present            = true;
    config.snapshotIntervalMs = intervalMs;
    config.snapshotResolution = Resolution::Svga;
    config.streamResolution   = Resolution::Vga;
    return config;
}

// ---------------------------------------------------------------------------
int main() {
    std::printf("\n-- wire contract --\n");
    {
        // The framing is a promise to every MJPEG decoder on the other side,
        // so it is asserted byte for byte rather than described.
        const String head = streamResponseHead();
        check("response head is 200 with the frozen multipart content type",
              std::string(head.c_str()).find(
                  "Content-Type: multipart/x-mixed-replace; boundary=frame\r\n")
                  != std::string::npos
              && std::string(head.c_str()).rfind("HTTP/1.1 200 OK\r\n", 0) == 0);
        check("response head ends with a blank line",
              std::string(head.c_str()).size() >= 4
              && std::string(head.c_str()).substr(std::string(head.c_str()).size() - 4) == "\r\n\r\n");

        const String part = streamPartHeader(2048);
        check("part header is exactly --frame + type + exact length + blank line",
              std::string(part.c_str()) ==
              "--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 2048\r\n\r\n");
        check("part terminator is CRLF",
              std::strcmp(STREAM_PART_TERMINATOR, "\r\n") == 0);
        check("boundary token is 'frame'", std::strcmp(STREAM_BOUNDARY, "frame") == 0);
    }

    std::printf("\n-- admission --\n");
    {
        // A board with no camera has nothing to stream and must not be able to
        // start one by asking politely.
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_devkit30");
        service.begin(board, &driver, 0x0badf00d, 0);
        check("non-camera board refuses a stream as not ready",
              service.requestStream(0) == StreamAdmission::NotReady);
        check("non-camera board never took the camera",
              service.owner() == Owner::None);
    }
    {
        CameraService service;
        FakeCameraDriver driver;
        driver.initResult = Failure::SensorNotDetected;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        check("failed camera refuses a stream as not ready",
              service.state() == State::Failed
              && service.requestStream(0) == StreamAdmission::NotReady);
    }
    {
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        check("ready camera grants the first stream",
              service.requestStream(0) == StreamAdmission::Granted);
        check("the lease is held by the stream owner",
              service.owner() == Owner::Stream);
        // The whole point of the strict lease: acquire() is re-entrant for its
        // own owner, and a second VIEWER must never be silently joined to the
        // first one's session.
        check("a second stream request is refused as in use",
              service.requestStream(0) == StreamAdmission::InUse);
        check("the refusal did not disturb the existing lease",
              service.owner() == Owner::Stream);

        service.releaseStream(0);
        check("releasing the lease frees the camera", service.owner() == Owner::None);
        check("a stream can be started again after release",
              service.requestStream(0) == StreamAdmission::Granted);
        service.releaseStream(0);
    }
    {
        // A scheduled capture holding the camera is a different fact from a
        // viewer holding it, and the two get different codes.
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.acquire(Owner::Capture, 0);
        check("a capture in progress refuses a stream as busy",
              service.requestStream(0) == StreamAdmission::Busy);
        service.release(Owner::Capture, 0);
    }

    std::printf("\n-- HTTP mapping --\n");
    {
        check("in-use maps to 409 stream_in_use",
              streamOutcomeFor(StreamAdmission::InUse).status == 409
              && std::string(streamOutcomeFor(StreamAdmission::InUse).body.c_str())
                     == "{\"error\":\"stream_in_use\"}");
        check("busy maps to 409 camera_busy",
              streamOutcomeFor(StreamAdmission::Busy).status == 409
              && std::string(streamOutcomeFor(StreamAdmission::Busy).body.c_str())
                     == "{\"error\":\"camera_busy\"}");
        check("not ready maps to 503 camera_not_ready",
              streamOutcomeFor(StreamAdmission::NotReady).status == 503
              && std::string(streamOutcomeFor(StreamAdmission::NotReady).body.c_str())
                     == "{\"error\":\"camera_not_ready\"}");
        check("granted is not an error the HTTP layer sends",
              streamOutcomeFor(StreamAdmission::Granted).status == 200
              && streamOutcomeFor(StreamAdmission::Granted).body.length() == 0);
    }

    std::printf("\n-- live resolution --\n");
    {
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);
        check("the sensor starts on the snapshot resolution",
              driver.lastResolution == Resolution::Svga);

        service.requestStream(0);
        check("opening a stream applies the configured live resolution",
              driver.lastResolution == Resolution::Vga);
        service.releaseStream(0);
        check("closing a stream puts the snapshot resolution back",
              driver.lastResolution == Resolution::Svga);
    }
    {
        // A sensor that refuses the size change is not a reason to refuse the
        // user a picture.
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);
        driver.refuseResize = true;
        check("a refused live resolution still grants the stream",
              service.requestStream(0) == StreamAdmission::Granted);
        service.releaseStream(0);
    }

    std::printf("\n-- session and framebuffer ownership --\n");
    {
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        StreamSession session(service, sink);
        check("open is granted", session.open(0) == StreamAdmission::Granted);
        check("the session is active", session.active());
        check("the response head reached the viewer",
              sink.bytes.find("multipart/x-mixed-replace; boundary=frame") != std::string::npos);

        for (int i = 0; i < 5; i++) check("pump sends a frame", session.pump(i));
        check("five frames were sent", session.framesSent() == 5);
        check("five boundaries went out", sink.count("--frame\r\n") == 5);
        check("every frame carried an exact content length",
              sink.count("Content-Length: 2048\r\n\r\n") == 5);
        check("five framebuffers were acquired", driver.captureCalls == 5);
        check("five framebuffers were returned", driver.releaseCalls == 5);
        check("no framebuffer is still borrowed", driver.leaked() == 0);
        check("no framebuffer was returned twice", driver.doubleReleases == 0);

        session.close(10);
        check("closing releases the camera lease", service.owner() == Owner::None);
        check("closing drops the socket exactly once", sink.closes == 1);
        check("closing left nothing borrowed", driver.leaked() == 0);

        session.close(11);
        check("closing twice is a no-op", sink.closes == 1);
    }

    std::printf("\n-- disconnect --\n");
    {
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        StreamSession session(service, sink);
        session.open(0);
        session.pump(1);
        const int capturesBefore = driver.captureCalls;

        // The viewer goes away between frames.
        sink.connectedFlag = false;
        check("a disconnected viewer ends the session", !session.pump(2));
        check("the end reason is the client closing",
              session.reason() == StreamEnd::ClientClosed);
        check("no frame was captured for a viewer that had already gone",
              driver.captureCalls == capturesBefore);
        check("disconnect released the camera lease", service.owner() == Owner::None);
        check("disconnect left no framebuffer borrowed", driver.leaked() == 0);
        check("the session is no longer active", !session.active());
    }
    {
        // The viewer vanishes mid-part, after the header is written but before
        // the JPEG. The framebuffer is in hand at that exact moment.
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        StreamSession session(service, sink);
        session.open(0);
        sink.failAfterWrites = sink.writes + 1;   // head + part header, then fail

        check("a failed write ends the session", !session.pump(1));
        check("the end reason is the write failing",
              session.reason() == StreamEnd::WriteFailed);
        check("the framebuffer held during the failed write was returned",
              driver.leaked() == 0 && driver.releaseCalls == driver.captureCalls);
        check("a write failure released the camera lease", service.owner() == Owner::None);
        check("a write failure did not double-release", driver.doubleReleases == 0);
    }
    {
        // The viewer is gone before the response head lands.
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);
        sink.failWrites = true;

        StreamSession session(service, sink);
        check("open still reports the lease was granted",
              session.open(0) == StreamAdmission::Granted);
        check("but the session never became active", !session.active());
        check("and the camera was handed straight back", service.owner() == Owner::None);
        check("and the socket was dropped", sink.closes == 1);
    }

    std::printf("\n-- camera failure during a live view --\n");
    {
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        StreamSession session(service, sink);
        session.open(0);
        session.pump(1);

        // One bad frame is a glitch, not an outage.
        driver.failCapture = true;
        check("a single failed frame keeps the session alive", session.pump(2));
        check("a single failed frame leaks nothing", driver.leaked() == 0);
        check("the camera is still ready after one failure",
              service.state() == State::Ready);

        // Three in a row is a camera that has stopped answering.
        check("the second failure keeps the session alive", session.pump(3));
        check("the third failure ends the session", !session.pump(4));
        check("the end reason is the camera being lost",
              session.reason() == StreamEnd::CameraLost);
        check("the camera is now failed", service.state() == State::Failed);
        check("the failure code names the sensor",
              service.failure() == Failure::SensorNotDetected);
        check("a lost camera still released the lease", service.owner() == Owner::None);
        check("a lost camera left no framebuffer borrowed", driver.leaked() == 0);

        // The node itself is untouched: nothing here reboots, marks offline or
        // stops MQTT. What it does do is refuse to pretend it can stream.
        check("a failed camera refuses to open another stream",
              service.requestStream(5) == StreamAdmission::NotReady);
    }
    {
        // A good frame clears the strike count, so an occasional dropped frame
        // over a long session never accumulates into a false failure.
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        StreamSession session(service, sink);
        session.open(0);
        for (int i = 0; i < 8; i++) {
            driver.failCapture = (i % 3 == 0);   // never three in a row
            session.pump(i + 1);
        }
        check("intermittent dropped frames never fail the camera",
              service.state() == State::Ready && session.active());
        check("intermittent dropped frames leak nothing", driver.leaked() == 0);
        session.close(20);
    }

    std::printf("\n-- snapshot vs stream concurrency --\n");
    {
        // The frozen rule, executed: a live view owns the camera, due snapshots
        // coalesce into ONE, and exactly one overdue capture runs on release.
        CameraService service;
        FakeCameraDriver driver;
        RecordingSink sink;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(1000), 0);   // a snapshot every second

        StreamSession session(service, sink);
        session.open(0);

        int produced = 0;
        // Fifty due ticks go by while the viewer watches.
        for (uint32_t t = 1000; t <= 51000; t += 1000) {
            if (service.tick(t).produced) produced++;
            session.pump(t);
        }
        check("no scheduled snapshot ran while the live view held the camera",
              produced == 0);
        check("the fifty due ticks left exactly one pending snapshot",
              service.duePending());
        check("the live view kept producing frames throughout",
              session.framesSent() == 51);
        check("nothing leaked across fifty coalesced due ticks",
              driver.leaked() == 0);

        session.close(52000);
        check("closing the live view released the camera", service.owner() == Owner::None);

        const CaptureEvent overdue = service.tick(52000);
        check("exactly one overdue snapshot runs after the stream closes",
              overdue.produced);
        check("the overdue snapshot cleared the pending flag", !service.duePending());

        // And it is ONE, not a burst of the fifty that were missed.
        int extra = 0;
        for (uint32_t t = 52001; t <= 52100; t += 10)
            if (service.tick(t).produced) extra++;
        check("no catch-up burst follows the overdue snapshot", extra == 0);
        check("the whole concurrency sequence leaked no framebuffer",
              driver.leaked() == 0);
        check("the whole concurrency sequence double-released nothing",
              driver.doubleReleases == 0 && driver.foreignReleases == 0);
    }
    {
        // The mirror case: a stream that starts while a snapshot is cached and
        // uncollected must not throw that frame away.
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(1000), 0);

        const CaptureEvent captured = service.tick(1000);
        check("a snapshot was cached before the live view", captured.produced);

        RecordingSink sink;
        StreamSession session(service, sink);
        session.open(1001);
        session.pump(1002);
        check("the cached capture is still retrievable during a live view",
              service.lookup(captured.captureId, 1003) == CaptureLookup::Found);
        session.close(1004);
        check("and still retrievable after it", 
              service.lookup(captured.captureId, 1005) == CaptureLookup::Found);
    }

    std::printf("\n-- the session never captures without the lease --\n");
    {
        CameraService service;
        FakeCameraDriver driver;
        const CameraBoard::Profile& board = boardNamed("bp_esp32cam");
        service.begin(board, &driver, 0x0badf00d, 0);
        service.applyConfig(streamConfig(), 0);

        check("borrowing a frame without the lease produces nothing",
              !service.borrowStreamFrame().valid());
        check("and calls the driver not at all", driver.captureCalls == 0);

        service.acquire(Owner::Capture, 0);
        check("borrowing a stream frame under the capture owner is refused",
              !service.borrowStreamFrame().valid());
        check("and still calls the driver not at all", driver.captureCalls == 0);
        service.release(Owner::Capture, 0);
    }

    std::printf("\n%s (%d failure%s)\n",
                failures == 0 ? "ALL TESTS PASSED" : "TESTS FAILED", failures,
                failures == 1 ? "" : "s");
    return failures == 0 ? 0 : 1;
}
