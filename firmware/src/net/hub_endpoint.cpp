#include "net/hub_endpoint.h"

namespace HubEndpoint {

namespace {
// millis() wraps every ~49 days. Unsigned subtraction is correct across the
// wrap; comparing the raw values is not.
inline bool elapsedAtLeast(uint32_t nowMs, uint32_t sinceMs, uint32_t windowMs) {
    return (uint32_t)(nowMs - sinceMs) >= windowMs;
}
}  // namespace

void Recovery::begin(const String& provisionedHost, uint32_t nowMs,
                     const Timing& timing) {
    provisioned_      = provisionedHost;
    active_           = provisionedHost;
    pendingEndpoint_  = "";
    pendingPersist_   = "";
    timing_           = timing;
    downSince_        = nowMs;
    lastResolveMs_    = nowMs;
    resolveAttempts_  = 0;
    down_             = false;
    resolveAttempted_ = false;
    recovered_        = false;
    endpointDirty_    = false;
    persistDirty_     = false;
}

Action Recovery::tick(bool wifiConnected, bool mqttConnected, uint32_t nowMs) {
    if (!wifiConnected) {
        // No link: this is a WiFi problem, which WifiManager already owns.
        // Forget the outage so a reconnect starts the window fresh instead
        // of resolving the moment the link returns.
        down_ = false;
        return Action::Idle;
    }

    if (mqttConnected) {
        down_ = false;
        // The active address has proved itself. If it was discovered rather
        // than provisioned, that is the point at which the contract says to
        // store it for future boots.
        if (recovered_ && active_ != provisioned_) {
            pendingPersist_ = active_;
            persistDirty_   = true;
            provisioned_    = active_;
            recovered_      = false;
        }
        return Action::Idle;
    }

    // WiFi is up and MQTT is not. That is the only situation in which the
    // stored Hub address is a plausible suspect.
    if (!down_) {
        down_      = true;
        downSince_ = nowMs;
        return Action::Idle;
    }
    if (!elapsedAtLeast(nowMs, downSince_, timing_.staleAfterMs)) {
        return Action::Idle;
    }
    if (resolveAttempted_ &&
        !elapsedAtLeast(nowMs, lastResolveMs_, timing_.retryIntervalMs)) {
        return Action::Idle;
    }
    return Action::ResolveFallback;
}

void Recovery::onResolved(const String& address, uint32_t nowMs) {
    lastResolveMs_    = nowMs;
    resolveAttempted_ = true;
    resolveAttempts_++;

    // Nothing resolved, or it resolved to where we already are. Either way
    // the endpoint we have is not replaced — and it stays the endpoint the
    // retry budget applies to.
    if (address.length() == 0 || address == active_) return;

    active_          = address;
    recovered_       = true;
    pendingEndpoint_ = address;
    endpointDirty_   = true;
    // The new endpoint gets its own full window to prove itself before the
    // next lookup.
    downSince_ = nowMs;
}

void Recovery::onResolveFailed(uint32_t nowMs) {
    lastResolveMs_    = nowMs;
    resolveAttempted_ = true;
    resolveAttempts_++;
    // Deliberately nothing else: the endpoint is unchanged, nothing is
    // persisted, and the existing MQTT retry/backoff carries on untouched.
}

bool Recovery::takeEndpointChange(String& host) {
    if (!endpointDirty_) return false;
    host           = pendingEndpoint_;
    endpointDirty_ = false;
    return true;
}

bool Recovery::takePersistRequest(String& host) {
    if (!persistDirty_) return false;
    host          = pendingPersist_;
    persistDirty_ = false;
    return true;
}

const char* fallbackName()      { return "nodegarden.local"; }
const char* fallbackQueryName() { return "nodegarden"; }

}  // namespace HubEndpoint
