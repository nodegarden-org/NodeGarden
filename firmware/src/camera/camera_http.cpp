#include "camera/camera_http.h"

#include <WebServer.h>

#include "camera/camera_http_contract.h"
#include "camera/camera_port_owner.h"
#include "camera/camera_stream.h"
#include "core/logging.h"

namespace {
Camera::CameraService* s_service = nullptr;
WebServer*             s_http    = nullptr;
bool                   s_running = false;

// ── The live session ────────────────────────────────────────────────────────
//
// The socket is DETACHED from the WebServer. WebServer drops its reference to
// the client at the end of handleClient() by assigning a fresh WiFiClient over
// it — it does not call stop() — and WiFiClient holds its file descriptor in a
// shared_ptr, so a copy taken here keeps the connection open after the handler
// has returned. That is what lets one frame go out per main-loop iteration
// instead of parking the whole node inside a request handler.
class WiFiClientSink : public Camera::StreamSink {
  public:
    void adopt(const WiFiClient& client) { client_ = client; }

    bool connected() const override {
        return const_cast<WiFiClient&>(client_).connected();
    }

    bool write(const uint8_t* data, size_t length) override {
        if (!client_.connected()) return false;
        // A short write is a failure, not something to resume: the part header
        // already promised an exact length, and a torn part desynchronises
        // every boundary after it.
        return client_.write(data, length) == length;
    }

    void close() override {
        client_.stop();
        client_ = WiFiClient();
    }

    // Give the socket back to the WebServer WITHOUT closing it. Used when the
    // stream was refused: the connection is still the WebServer's to answer
    // the error on, and dropping only our reference leaves its own intact.
    void detach() { client_ = WiFiClient(); }

  private:
    WiFiClient client_;
};

WiFiClientSink        s_sink;
Camera::StreamSession* s_session = nullptr;

void endStream() {
    if (s_session == nullptr) return;
    delete s_session;  // destructor closes: lease released, socket dropped
    s_session = nullptr;
}

void send(const Camera::HttpOutcome& outcome) {
    if (outcome.serveFrame) {
        const Camera::CaptureCache& cache = s_service->cache();
        // Content-Length is set from the cached length rather than left to the
        // server's chunking, because the hub bounds and verifies the body it
        // reads and a chunked response would give it nothing to check against.
        s_http->setContentLength(cache.length());
        s_http->sendHeader(Camera::CAPTURE_ID_HEADER, outcome.captureId);
        s_http->send(200, Camera::JPEG_CONTENT_TYPE, "");
        s_http->client().write(cache.data(), cache.length());
        return;
    }
    s_http->send(outcome.status, outcome.contentType, outcome.body);
}

void handleCapture() {
    if (s_service == nullptr) {
        send(Camera::internalFailure());
        return;
    }
    const uint32_t now = millis();

    // The PRODUCT contract: fetch the frame this id names, or say why not.
    if (s_http->hasArg("capture_id")) {
        const String requested = s_http->arg("capture_id");
        const Camera::HttpOutcome outcome =
            Camera::outcomeFor(s_service->lookup(requested, now), requested);
        if (outcome.status != 200)
            LOG_W("cam: /capture?capture_id=%s -> %d", requested.c_str(),
                  outcome.status);
        send(outcome);
        // Only a delivered frame counts as collected. Marking it served on an
        // error would free the slot the hub is still retrying for.
        if (outcome.status == 200) s_service->markServed(now);
        return;
    }

    // The DIAGNOSTIC form: whatever is cached right now. It deliberately does
    // NOT capture — a second way to produce a product frame would give the hub
    // two capture semantics and no way to tell the resulting images apart.
    const Camera::CaptureLookup lookup = s_service->current(now);
    const Camera::HttpOutcome outcome =
        Camera::outcomeFor(lookup, s_service->cache().captureId());
    if (outcome.status != 200)
        LOG_W("cam: /capture (no id) -> %d", outcome.status);
    send(outcome);
}

void handleStream() {
    if (s_service == nullptr) {
        send(Camera::internalFailure());
        return;
    }
    const uint32_t now = millis();

    // One session at a time, and CameraService is the one that says so. A
    // second viewer reaching this line while a session is live gets 409 from
    // the SAME lease the first viewer holds — there is no second lock here to
    // disagree with it.
    if (s_session != nullptr) {
        send(Camera::streamOutcomeFor(Camera::StreamAdmission::InUse));
        return;
    }

    Camera::StreamSession* session = new Camera::StreamSession(*s_service, s_sink);
    // Adopt the socket BEFORE opening: open() writes the response head to it.
    s_sink.adopt(s_http->client());

    const Camera::StreamAdmission admission = session->open(now);
    if (admission != Camera::StreamAdmission::Granted) {
        delete session;
        // Nothing was written, so the WebServer's own response path is still
        // usable for the error — but only if we let go of the socket first.
        s_sink.detach();
        const Camera::HttpOutcome outcome = Camera::streamOutcomeFor(admission);
        LOG_W("cam: /stream -> %d", outcome.status);
        send(outcome);
        return;
    }
    if (!session->active()) {
        // Granted, but the viewer vanished before the head landed. open() has
        // already given the lease back and closed the sink.
        delete session;
        return;
    }
    s_session = session;
}

void handleNotFound() {
    s_http->send(404, Camera::JSON_CONTENT_TYPE, "{\"error\":\"not_found\"}");
}

void start() {
    if (s_running) return;
    s_http = new WebServer(80);
    s_http->on("/capture", HTTP_GET, handleCapture);
    s_http->on("/stream", HTTP_GET, handleStream);
    s_http->onNotFound(handleNotFound);
    s_http->begin();
    s_running = true;
    LOG_I("cam: operational HTTP service listening on :80");
}

void stop() {
    if (!s_running) return;
    // End the live view before the port goes. A node dropping into recovery
    // must release everything the portal needs, and a session left holding the
    // camera lease would block the next boot's first snapshot too.
    endStream();
    s_http->stop();
    delete s_http;
    s_http    = nullptr;
    s_running = false;
    LOG_I("cam: operational HTTP service stopped (port released)");
}
}  // namespace

void CameraHttp::begin(Camera::CameraService* service) { s_service = service; }

void CameraHttp::ensureOwnership(bool wifiConnected, bool portalActive) {
    const bool cameraReady = s_service != nullptr &&
                             s_service->state() == Camera::State::Ready;
    const bool wanted = Camera::portOwnerFor(cameraReady, wifiConnected,
                                             portalActive) ==
                        Camera::PortOwner::CameraHttp;

    if (wanted && !s_running)  start();
    if (!wanted && s_running)  stop();
}

void CameraHttp::tick() {
    if (!s_running) return;

    // One frame, then straight back to the main loop, which is what keeps
    // MQTT, config delivery and the measurement scheduler running underneath a
    // live view.
    if (s_session != nullptr && !s_session->pump(millis())) endStream();

    // Still serve requests while streaming: that is how a second viewer gets a
    // prompt 409 instead of a connection that hangs in the accept backlog.
    s_http->handleClient();
}

bool CameraHttp::running() { return s_running; }
