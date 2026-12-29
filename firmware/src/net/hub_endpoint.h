#pragma once
// ============================================================================
//  Hub endpoint recovery — stale address self-healing.
//
//  The documented NodeGarden discovery contract (docs/ARCHITECTURE_HAPPY_PATH.md,
//  docs/HUB_FAILURE_HANDLING.md) is:
//
//      use the provisioned Hub address
//        -> it stops working (DHCP moved the Hub, wrong address at flash time)
//        -> resolve `nodegarden.local` over mDNS
//        -> reconnect to the address that answers
//        -> store the confirmed address for future boots
//
//  `nodegarden.local` is the RECOVERY path, never the primary one. Flashing
//  still writes a concrete Hub address into NVS and that address is always
//  tried first; this only exists so a node whose stored address went stale
//  heals itself instead of needing to be re-provisioned.
//
//  This class is the policy half and nothing else: it owns *whether* and
//  *when*, and never touches a socket. The caller performs the mDNS lookup,
//  re-points the MQTT client and writes NVS, which is what makes the whole
//  contract testable on a host compiler.
// ============================================================================
#include <Arduino.h>

namespace HubEndpoint {

// What the caller should do on this tick.
enum class Action : uint8_t {
    Idle,             // nothing to do
    ResolveFallback,  // look the fallback name up over mDNS now
};

// Overridable so a test can drive the state machine without waiting in real
// time, and so a bench build can shorten the windows.
struct Timing {
    // How long MQTT may be down on a *working* WiFi link before the stored
    // Hub address is treated as suspect. Long enough that an ordinary broker
    // restart or a slow boot never triggers discovery.
    uint32_t staleAfterMs = 30000;
    // Minimum spacing between mDNS lookups. Without it a Hub that is simply
    // switched off would turn into a tight query loop for as long as it
    // stays off.
    uint32_t retryIntervalMs = 60000;
};

class Recovery {
public:
    // provisionedHost is what NVS currently holds — the address flashing
    // wrote, or the last address that proved itself.
    void begin(const String& provisionedHost, uint32_t nowMs,
               const Timing& timing = Timing{});

    // Drive once per loop with the facts as they are right now.
    //
    // mDNS is never asked for before WiFi is up: without a link there is no
    // multicast to send and a failed lookup would only burn the retry budget.
    Action tick(bool wifiConnected, bool mqttConnected, uint32_t nowMs);

    // Outcome of the lookup the caller performed. An empty or unchanged
    // address is not an endpoint change: a known-good endpoint is never
    // replaced by something that did not resolve.
    void onResolved(const String& address, uint32_t nowMs);
    void onResolveFailed(uint32_t nowMs);

    // True once, when the caller must re-point the MQTT client (and the NTP
    // client, which uses the same Hub) at a newly discovered address.
    bool takeEndpointChange(String& host);

    // True once, when a discovered address has actually carried a successful
    // connection and should therefore be persisted. A resolution that never
    // connected is never written to NVS.
    bool takePersistRequest(String& host);

    const String& activeHost() const { return active_; }
    const String& provisionedHost() const { return provisioned_; }
    bool usingRecoveredHost() const { return recovered_; }
    // Exposed for the alive log; not part of the contract.
    uint32_t resolveAttempts() const { return resolveAttempts_; }

private:
    String   provisioned_;
    String   active_;
    String   pendingEndpoint_;
    String   pendingPersist_;
    Timing   timing_{};
    uint32_t downSince_      = 0;
    uint32_t lastResolveMs_  = 0;
    uint32_t resolveAttempts_ = 0;
    bool     down_           = false;
    bool     resolveAttempted_ = false;
    bool     recovered_      = false;
    bool     endpointDirty_  = false;
    bool     persistDirty_   = false;
};

// The one name the recovery path knows. Deliberately a constant and not a
// setting: it is the appliance identity install.sh publishes and verifies.
const char* fallbackName();

// The same name without the `.local` suffix, which is what the ESP32 mDNS
// query API expects.
const char* fallbackQueryName();

}  // namespace HubEndpoint
