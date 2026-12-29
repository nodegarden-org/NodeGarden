#pragma once
// A fake CameraDriver for host tests.
//
// It fabricates BYTES, not evidence. Nothing it returns says anything about a
// real OV2640, real PSRAM, real JPEG structure or real capture latency — it
// exists so the state machine, ownership, scheduling and protocol rules above
// the hardware boundary can be executed rather than inspected.
//
// Its one non-obvious job is bookkeeping: it counts every framebuffer handed
// out and every one returned, so a test can assert the hard invariant
// ("released exactly once") instead of trusting it.

#include <map>
#include <vector>

#include "camera/camera_driver.h"

class FakeCameraDriver : public Camera::CameraDriver {
  public:
    // ── Programmable behaviour ─────────────────────────────────
    Camera::Failure initResult   = Camera::Failure::None;
    size_t          psram        = 4 * 1024 * 1024;
    bool            failCapture  = false;
    bool            refuseResize = false;
    size_t          frameLength  = 2048;

    // ── Observations ───────────────────────────────────────────
    int  initCalls        = 0;
    int  captureCalls     = 0;
    int  releaseCalls     = 0;
    int  resolutionCalls  = 0;
    int  shutdownCalls    = 0;
    int  doubleReleases   = 0;   // a frame returned more than once
    int  foreignReleases  = 0;   // a frame this driver never issued
    Camera::Resolution lastResolution = Camera::Resolution::Svga;
    Camera::Resolution initResolution = Camera::Resolution::Svga;

    Camera::Failure init(const Camera::DriverConfig& config) override {
        initCalls++;
        initResolution = config.resolution;
        lastResolution = config.resolution;
        return initResult;
    }

    size_t psramBytes() const override { return psram; }

    Camera::Frame capture() override {
        captureCalls++;
        if (failCapture) return Camera::Frame{};

        // Each frame gets its own buffer and its own identity, so returning
        // the "same" frame twice is detectable rather than harmless.
        const int id = nextId_++;
        auto& buffer = buffers_[id];
        buffer.assign(frameLength, static_cast<uint8_t>(0xA0 + (id & 0x0f)));
        outstanding_[id] = true;

        Camera::Frame frame;
        frame.data   = buffer.data();
        frame.length = buffer.size();
        frame.handle = reinterpret_cast<void*>(static_cast<intptr_t>(id));
        return frame;
    }

    void releaseFrame(const Camera::Frame& frame) override {
        releaseCalls++;
        const int id = static_cast<int>(reinterpret_cast<intptr_t>(frame.handle));
        auto it = outstanding_.find(id);
        if (it == outstanding_.end()) { foreignReleases++; return; }
        if (!it->second) { doubleReleases++; return; }
        it->second = false;
    }

    bool applyResolution(Camera::Resolution resolution) override {
        resolutionCalls++;
        if (refuseResize) return false;
        lastResolution = resolution;
        return true;
    }

    const char* sensorName() const override { return "OV2640"; }

    void shutdown() override { shutdownCalls++; }

    // How many frames are still borrowed. Must be zero at every quiet point.
    int leaked() const {
        int n = 0;
        for (const auto& entry : outstanding_) if (entry.second) n++;
        return n;
    }

  private:
    int                          nextId_ = 1;
    std::map<int, std::vector<uint8_t>> buffers_;
    std::map<int, bool>          outstanding_;
};
