#include "net/wifi_manager.h"

#include <WiFi.h>

#include <atomic>

#include "config.h"
#include "core/logging.h"
#include "core/node_identity.h"
#include "storage/nvs_store.h"
#include "net/captive_portal.h"
#include "runtime/diagnostics.h"

namespace {
enum class State { CONNECTING, CONNECTED, RECOVERY };

State    s_state           = State::CONNECTING;
String   s_ssid, s_pass;
uint32_t s_connectingSince = 0;   // when the current CONNECTING phase began
uint32_t s_lastAttempt     = 0;   // last WiFi.begin() issue time
bool     s_credsDirty      = false;

// STA link losses (lossCount()). Written only by onStaEvent, in Arduino's
// "arduino_events" task, which preempts the application task at any point
// (pinned core: priority ESP_TASKD_EVENT_PRIO - 1 on core 1, as loop());
// hence atomic. Constant-initialized: valid before any task runs, never
// destroyed. The release increment pairs with lossCount()'s acquire load.
std::atomic<uint32_t> s_losses(0);

// Arduino calls this for every Wi-Fi event, in its event task, after it has
// updated WiFi.status() and after any auto-reconnect it starts (WiFi.begin()
// there). Events are delivered one at a time, in order, so a loss is counted
// before the GOT_IP of the reconnection is even processed. It only counts:
// no Tracker, no MQTT client, no logging, no allocation.
void onStaEvent(arduino_event_t* e) {
    switch (e->event_id) {
        case ARDUINO_EVENT_WIFI_STA_DISCONNECTED:
        case ARDUINO_EVENT_WIFI_STA_LOST_IP:
        case ARDUINO_EVENT_WIFI_STA_STOP:
            break;
        case ARDUINO_EVENT_WIFI_STA_GOT_IP:
            // A new address without a reported loss (DHCP): lwIP aborts the
            // sockets bound to the old one, so it is a loss of the transport.
            if (e->event_info.got_ip.ip_changed) break;
            return;
        default:
            return;
    }
    s_losses.fetch_add(1, std::memory_order_release);
}

void startStaAttempt() {
    LOG_I("wifi: STA attempt ssid=%s", s_ssid.c_str());
    WiFi.begin(s_ssid.c_str(), s_pass.c_str());
    s_lastAttempt = millis();
}

void enterConnecting() {
    LOG_I("wifi: Tier-1 connecting");
    s_state           = State::CONNECTING;
    s_connectingSince = millis();
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    startStaAttempt();
}

void enterRecovery() {
    LOG_W("wifi: Tier-1 exhausted (>%lus) -> Tier-2 recovery (captive portal)",
          (unsigned long)(NG_WIFI_TIER1_WINDOW_MS / 1000));
    s_state = State::RECOVERY;
    WiFi.mode(WIFI_AP_STA);          // AP for portal, STA keeps retrying
    CaptivePortal::start(NodeIdentity::nodeId());
    startStaAttempt();
}

void enterConnected() {
    if (s_state == State::RECOVERY) {
        CaptivePortal::stop();
        WiFi.mode(WIFI_STA);
    }
    s_state = State::CONNECTED;
    Diagnostics::onWifiConnect();
    LOG_I("wifi: connected ip=%s rssi=%d", WiFi.localIP().toString().c_str(),
          WiFi.RSSI());
}
}  // namespace

void WifiManager::begin(const String& ssid, const String& pass) {
    s_ssid = ssid;
    s_pass = pass;
    WiFi.persistent(false);
    // Before the first WiFi.mode(): Arduino's event list is a plain vector
    // that its event task iterates without a lock, so it is extended here,
    // while no Wi-Fi event can be in flight, and never again. begin() runs
    // once, in setup().
    WiFi.onEvent(onStaEvent);
    enterConnecting();
}

uint32_t WifiManager::lossCount() { return s_losses.load(std::memory_order_acquire); }

void WifiManager::setCredentials(const String& ssid, const String& pass) {
    LOG_I("wifi: new credentials ssid=%s", ssid.c_str());
    s_ssid = ssid;
    s_pass = pass;
    NvsStore::updateWifi(ssid, pass);  // persist
    s_credsDirty = true;               // force immediate (re)attempt in tick()
}

void WifiManager::tick() {
    if (s_state == State::RECOVERY) CaptivePortal::tick();

    const wl_status_t st = WiFi.status();

    switch (s_state) {
        case State::CONNECTING:
            if (st == WL_CONNECTED) { enterConnected(); break; }
            if (s_credsDirty) { s_credsDirty = false; startStaAttempt(); break; }
            if (millis() - s_lastAttempt >= NG_WIFI_TIER1_RETRY_MS) startStaAttempt();
            if (millis() - s_connectingSince >= NG_WIFI_TIER1_WINDOW_MS) enterRecovery();
            break;

        case State::RECOVERY:
            if (st == WL_CONNECTED) { enterConnected(); break; }
            if (s_credsDirty) { s_credsDirty = false; startStaAttempt(); break; }
            if (millis() - s_lastAttempt >= NG_WIFI_TIER2_RETRY_MS) startStaAttempt();
            break;

        case State::CONNECTED:
            if (st != WL_CONNECTED) {
                LOG_W("wifi: connection lost -> back to Tier-1");
                enterConnecting();
            }
            break;
    }
}

bool WifiManager::connected() {
    return s_state == State::CONNECTED && WiFi.status() == WL_CONNECTED;
}
bool   WifiManager::inRecovery() { return s_state == State::RECOVERY; }
String WifiManager::ip()         { return WiFi.localIP().toString(); }
int    WifiManager::rssi()       { return WiFi.RSSI(); }
