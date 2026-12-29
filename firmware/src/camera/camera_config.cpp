#include "camera/camera_config.h"

#include "core/logging.h"

namespace {
// The hub caps intervals at (2^32-1)/1000 seconds precisely so this
// multiplication cannot wrap; the node re-checks rather than trusting it,
// because a wrapped interval reads as "capture constantly" and nothing
// anywhere would report a fault.
constexpr uint32_t MAX_INTERVAL_S = (0xffffffffUL) / 1000UL;
}  // namespace

bool Camera::parseConfig(JsonDocument& doc, Config& out) {
    out = Config();
    Config& config = out;

    // Absent and null are both "no camera"; any other non-object is a
    // camera member this node cannot apply, which is not the same thing.
    if (doc["camera"].isNull()) return true;
    if (!doc["camera"].is<JsonObject>()) {
        LOG_E("cam: camera member is not an object; not applied");
        return false;
    }
    JsonObject camera = doc["camera"].as<JsonObject>();

    config.present = true;

    if (camera["snapshot_interval"].is<uint32_t>()) {
        const uint32_t seconds = camera["snapshot_interval"].as<uint32_t>();
        if (seconds > 0 && seconds <= MAX_INTERVAL_S) {
            config.snapshotIntervalMs = seconds * 1000UL;
        } else {
            LOG_W("cam: snapshot_interval %u out of range -> no schedule",
                  (unsigned)seconds);
        }
    } else {
        LOG_W("cam: camera configured without a snapshot_interval");
    }

    // Alpha snapshot sizes are VGA and SVGA, with SVGA the default. UXGA is
    // parsed because existing configs carry it and refusing one would break a
    // node the hub considers correctly configured — it stays an ADVANCED,
    // HARDWARE-PENDING value that makes no frame-rate or file-size promise.
    // Anything else (sxga, wxga, a future value) falls back to the default
    // rather than stopping the camera.
    config.snapshotResolution = parseResolution(
        camera["snapshot_resolution"] | "", Resolution::Svga);

    // Parsed and stored for the live-view pass. Nothing reads it yet: there is
    // no /stream in this firmware, and storing the applied value is not the
    // same as implementing it.
    config.streamResolution = parseResolution(
        camera["stream_resolution"] | "", Resolution::Vga);

    // hub | sd | both may all appear in historical configs. Wired Alpha
    // implements ONE storage product: the hub fetches over HTTP. The value is
    // kept so the node can report what it was told, and it never routes a
    // capture anywhere — there is no SD path to route it to.
    config.storageMode = String((const char*)(camera["storage_mode"] | "hub"));
    if (config.storageMode != "hub") {
        LOG_W("cam: storage_mode '%s' is not implemented; captures use the hub "
              "path", config.storageMode.c_str());
    }

    return true;
}
